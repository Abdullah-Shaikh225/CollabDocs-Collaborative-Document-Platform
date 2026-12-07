
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet

from collabdocs.filters import TagFilter
from collabdocs.middleware import set_audit_actor
from collabdocs.models import AuditLog, Tag, WorkspaceMember
from collabdocs.serializers.tags import TagSerializer


DUPLICATE_MESSAGE = 'A tag with this name already exists.'


class TagViewSet(ModelViewSet):
    serializer_class = TagSerializer
    permission_classes = [IsAuthenticated]
    lookup_field = 'id'
    lookup_value_regex = (
        r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-'
        r'[0-9a-fA-F]{4}-[0-9a-fA-F]{12}'
    )
    filter_backends = [DjangoFilterBackend]
    filterset_class = TagFilter

    http_method_names = [
        'get', 'post', 'put', 'patch', 'delete', 'head', 'options',
    ]

    def _workspace_ids(self):
        return WorkspaceMember.objects.filter(
            user=self.request.user
        ).values_list('workspace_id', flat=True)

    def get_queryset(self):
        user = self.request.user

        if not user.is_authenticated:
            return Tag.objects.none()

        workspace_ids = self._workspace_ids()

        visible_tag_ids = Tag.documents.through.objects.filter(
            document__workspace_id__in=workspace_ids
        ).values_list('tag_id', flat=True)

        return (
            Tag.objects.filter(
                Q(id__in=visible_tag_ids) | Q(created_by=user)
            )
            .annotate(
                document_count=Count(
                    'documents',
                    filter=Q(
                        documents__workspace_id__in=workspace_ids
                    ),
                    distinct=True,
                )
            )
            .distinct()
            .order_by('name')
        )

    def _check_can_manage(self, tag):
        workspace_ids = set(
            tag.documents.values_list(
                'workspace_id', flat=True
            ).distinct()
        )

        if not workspace_ids:
            if tag.created_by_id != self.request.user.pk:
                raise PermissionDenied(
                    'Only the tag creator can manage an unused tag.'
                )
            return

        managed = set(
            WorkspaceMember.objects.filter(
                user=self.request.user,
                workspace_id__in=workspace_ids,
                role__in=(
                    WorkspaceMember.Role.ADMIN,
                    WorkspaceMember.Role.EDITOR,
                ),
            ).values_list('workspace_id', flat=True)
        )

        if workspace_ids - managed:
            raise PermissionDenied(
                'You need admin or editor access in every workspace '
                'that uses this tag to change or delete it.'
            )

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        name = serializer.validated_data['name']

        if Tag.objects.filter(name__iexact=name).exists():
            return Response(
                {'detail': DUPLICATE_MESSAGE},
                status=status.HTTP_409_CONFLICT,
            )

        try:
            with transaction.atomic():
                set_audit_actor(request.user)
                tag = serializer.save(created_by=request.user)

                documents = serializer.validated_data.get(
                    'documents', []
                )

                if documents:
                    tag.documents.set(documents)

        except IntegrityError:
            return Response(
                {'detail': DUPLICATE_MESSAGE},
                status=status.HTTP_409_CONFLICT,
            )

        tag = self.get_queryset().get(pk=tag.pk)

        return Response(
            self.get_serializer(tag).data,
            status=status.HTTP_201_CREATED,
        )

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop('partial', False)
        tag = self.get_object()

        self._check_can_manage(tag)

        serializer = self.get_serializer(
            tag,
            data=request.data,
            partial=partial,
        )
        serializer.is_valid(raise_exception=True)

        name = serializer.validated_data.get('name')

        if name and Tag.objects.filter(
            name__iexact=name
        ).exclude(pk=tag.pk).exists():
            return Response(
                {'detail': DUPLICATE_MESSAGE},
                status=status.HTTP_409_CONFLICT,
            )

        try:
            with transaction.atomic():
                set_audit_actor(request.user)
                tag = serializer.save()

                if 'documents' in serializer.validated_data:
                    documents = serializer.validated_data['documents']
                    tag.documents.set(documents)

        except IntegrityError:
            return Response(
                {'detail': DUPLICATE_MESSAGE},
                status=status.HTTP_409_CONFLICT,
            )

        return Response(self.get_serializer(tag).data)

    def perform_destroy(self, instance):
        self._check_can_manage(instance)

        object_id = str(instance.pk)

        with transaction.atomic():
            instance.delete()

            AuditLog.objects.create(
                actor=self.request.user,
                action='tag_deleted',
                model_name='Tag',
                object_id=object_id,
            )

    @action(detail=False, methods=['get'], url_path='popular')
    def popular(self, request):
        try:
            limit = max(
                1,
                min(int(request.query_params.get('limit', 5)), 50),
            )
        except ValueError:
            limit = 5

        tags = self.get_queryset().filter(
            document_count__gt=0
        ).order_by('-document_count', 'name')[:limit]

        return Response(
            self.get_serializer(tags, many=True).data
        )
