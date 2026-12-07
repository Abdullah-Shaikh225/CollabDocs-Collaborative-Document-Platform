from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet

from collabdocs.models import AuditLog, Tag, WorkspaceMember
from collabdocs.serializers.documents import TagCreateSerializer, TagSerializer
from collabdocs.middleware import set_audit_actor


class TagViewSet(ModelViewSet):
    serializer_class = TagSerializer
    lookup_field = 'id'
    lookup_value_regex = (
        r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-'
        r'[0-9a-fA-F]{4}-[0-9a-fA-F]{12}'
    )
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        if not self.request.user.is_authenticated:
            return Tag.objects.none()
        return (
            Tag.objects.filter(
                documents__workspace__members__user=self.request.user,
            )
            .annotate(
                document_count=Count(
                    'documents',
                    filter=Q(
                        documents__workspace__members__user=self.request.user,
                    ),
                    distinct=True,
                )
            )
            .distinct()
        )

    def get_serializer_class(self):
        if self.action == 'create':
            return TagCreateSerializer
        return TagSerializer

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                set_audit_actor(request.user)
                tag = serializer.save()
        except IntegrityError as exc:
            raise ValidationError(
                {'detail': 'Could not create tag because of a database conflict.'}
            ) from exc
        tag = self.get_queryset().get(pk=tag.pk)
        return Response(
            TagSerializer(tag, context=self.get_serializer_context()).data,
            status=status.HTTP_201_CREATED,
        )

    def _ensure_all_workspaces_editable(self, tag):
        workspace_ids = set(
            tag.documents.values_list('workspace_id', flat=True).distinct()
        )
        editable_workspace_ids = set(
            WorkspaceMember.objects.filter(
                workspace_id__in=workspace_ids,
                user=self.request.user,
                role__in=(
                    WorkspaceMember.Role.ADMIN,
                    WorkspaceMember.Role.EDITOR,
                ),
            ).values_list('workspace_id', flat=True)
        )
        if not workspace_ids or editable_workspace_ids != workspace_ids:
            raise PermissionDenied(
                'You must be an editor or admin in every workspace using this tag.'
            )

    def perform_update(self, serializer):
        self._ensure_all_workspaces_editable(serializer.instance)
        with transaction.atomic():
            set_audit_actor(self.request.user)
            serializer.save()

    def perform_destroy(self, instance):
        self._ensure_all_workspaces_editable(instance)
        object_id = str(instance.pk)
        with transaction.atomic():
            instance.delete()
            AuditLog.objects.create(
                actor=self.request.user,
                action='tag_deleted',
                model_name='Tag',
                object_id=object_id,
            )
