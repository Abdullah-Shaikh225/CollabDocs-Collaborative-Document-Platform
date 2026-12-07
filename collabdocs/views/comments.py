from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet

from collabdocs.models import Comment
from collabdocs.permissions import (
    IsCommentAuthor,
    IsCommentAuthorOrWorkspaceAdmin,
    IsWorkspaceMember,
)
from collabdocs.serializers.documents import CommentSerializer
from collabdocs.middleware import set_audit_actor


class CommentViewSet(ModelViewSet):
    serializer_class = CommentSerializer
    lookup_field = 'id'
    lookup_value_regex = (
        r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-'
        r'[0-9a-fA-F]{4}-[0-9a-fA-F]{12}'
    )

    def get_permissions(self):
        if self.action in ('update', 'partial_update'):
            permission_classes = [IsAuthenticated, IsCommentAuthor]
        elif self.action == 'destroy':
            permission_classes = [IsAuthenticated, IsCommentAuthorOrWorkspaceAdmin]
        else:
            permission_classes = [IsAuthenticated, IsWorkspaceMember]
        return [permission() for permission in permission_classes]

    def get_queryset(self):
        if not self.request.user.is_authenticated:
            return Comment.objects.none()
        queryset = (
            Comment.objects.filter(
                document__workspace__members__user=self.request.user,
            )
            .select_related('document', 'author', 'parent')
            .prefetch_related('replies')
            .annotate(reply_count=Count('replies', distinct=True))
            .distinct()
        )
        search = self.request.query_params.get('search')
        if search:
            queryset = queryset.filter(
                Q(content__icontains=search)
                | Q(author__username__icontains=search)
                | Q(author__email__icontains=search)
            )
        return queryset.order_by('-created_at')

    def perform_create(self, serializer):
        document = serializer.validated_data.get('document')
        if document is None:
            raise ValidationError({'document': 'This field is required.'})
        self.check_object_permissions(
            self.request,
            document,
        )
        try:
            with transaction.atomic():
                set_audit_actor(self.request.user)
                comment = serializer.save(author=self.request.user)
                comment._audit_actor = self.request.user
        except IntegrityError as exc:
            raise ValidationError(
                {'detail': 'Could not create comment because of a database conflict.'}
            ) from exc

    def perform_update(self, serializer):
        with transaction.atomic():
            set_audit_actor(self.request.user)
            serializer.save()

    def perform_destroy(self, instance):
        from collabdocs.models import AuditLog

        object_id = str(instance.pk)
        with transaction.atomic():
            instance.delete()
            AuditLog.objects.create(
                actor=self.request.user,
                action='comment_deleted',
                model_name='Comment',
                object_id=object_id,
            )
