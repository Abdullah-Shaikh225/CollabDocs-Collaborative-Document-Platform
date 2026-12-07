
from django.db import IntegrityError, transaction
from django.db.models import Count, Q

from django_filters.rest_framework import DjangoFilterBackend

from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet

from collabdocs.filters import CommentFilter
from collabdocs.middleware import set_audit_actor
from collabdocs.models import AuditLog, Comment, WorkspaceMember
from collabdocs.permissions import CanAccessComment, IsWorkspaceMember
from collabdocs.serializers.comments import CommentSerializer


class CommentViewSet(ModelViewSet):
    serializer_class = CommentSerializer
    permission_classes = [IsAuthenticated, CanAccessComment]

    lookup_field = 'id'
    lookup_value_regex = (
        r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-'
        r'[0-9a-fA-F]{4}-[0-9a-fA-F]{12}'
    )

    filter_backends = [DjangoFilterBackend]
    filterset_class = CommentFilter

    http_method_names = [
        'get', 'post', 'put', 'patch', 'delete', 'head', 'options',
    ]

    def get_permissions(self):
        if self.action == 'list':
            permission_classes = [
                IsAuthenticated,
                IsWorkspaceMember,
            ]
        else:
            permission_classes = self.permission_classes

        return [
            permission() for permission in permission_classes
        ]

    def get_queryset(self):
        if not self.request.user.is_authenticated:
            return Comment.objects.none()

        workspace_ids = WorkspaceMember.objects.filter(
            user=self.request.user
        ).values_list('workspace_id', flat=True)

        queryset = (
            Comment.objects.filter(
                document__workspace_id__in=workspace_ids
            )
            .select_related(
                'author',
                'document',
                'parent',
            )
            .annotate(
                reply_count=Count('replies', distinct=True)
            )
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
            raise ValidationError({
                'document': 'This field is required.'
            })

        is_member = WorkspaceMember.objects.filter(
            workspace=document.workspace,
            user=self.request.user,
        ).exists()

        if not is_member:
            raise ValidationError({
                'detail': 'You must be a workspace member to comment.'
            })

        try:
            with transaction.atomic():
                set_audit_actor(self.request.user)

                comment = serializer.save(
                    author=self.request.user
                )

                comment._audit_actor = self.request.user

        except IntegrityError as exc:
            raise ValidationError({
                'detail': (
                    'Could not create comment because of '
                    'a database conflict.'
                )
            }) from exc

    def perform_update(self, serializer):
        with transaction.atomic():
            set_audit_actor(self.request.user)

            comment = serializer.save()
            comment._audit_actor = self.request.user

    def perform_destroy(self, instance):
        object_id = str(instance.pk)

        with transaction.atomic():
            set_audit_actor(self.request.user)

            thread_ids = [instance.id]
            frontier = [instance.id]

            while frontier:
                frontier = list(
                    Comment.objects.filter(
                        parent_id__in=frontier
                    ).values_list('id', flat=True)
                )

                thread_ids.extend(frontier)

            Comment.objects.filter(
                id__in=thread_ids
            ).delete()

            AuditLog.objects.create(
                actor=self.request.user,
                action='comment_deleted',
                model_name='Comment',
                object_id=object_id,
            )

    @action(
        detail=True,
        methods=['get'],
        url_path='replies',
    )
    def replies(self, request, id=None):
        comment = self.get_object()

        replies = self.get_queryset().filter(
            parent=comment
        )

        return Response(
            self.get_serializer(
                replies,
                many=True,
            ).data
        )
