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
from collabdocs.models import Tag, WorkspaceMember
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
        """Only tags the user is allowed to see:
        - tags used on a document in a workspace the user belongs to, or
        - tags the user created themselves (so a new tag can be seen and
          managed before it is attached to a document).
        document_count only counts documents in the user's own workspaces."""
        user = self.request.user
        if not user.is_authenticated:
            return Tag.objects.none()
        workspace_ids = self._workspace_ids()
        visible_tag_ids = Tag.documents.through.objects.filter(
            document__workspace_id__in=workspace_ids
        ).values_list('tag_id', flat=True)
        return (
            Tag.objects.filter(Q(id__in=visible_tag_ids) | Q(created_by=user))
            .annotate(
                document_count=Count(
                    'documents',
                    filter=Q(documents__workspace_id__in=workspace_ids),
                    distinct=True,
                )
            )
            .order_by('name')
        )

    def _check_can_manage(self, tag):
        """Tags are global, so renaming/deleting needs editor+ rights in every
        workspace that already uses the tag."""
        used_in = set(tag.documents.values_list('workspace_id', flat=True))
        if not used_in:
            return
        managed = set(
            WorkspaceMember.objects.filter(
                user=self.request.user,
                workspace_id__in=used_in,
                role__in=(WorkspaceMember.Role.ADMIN, WorkspaceMember.Role.EDITOR),
            ).values_list('workspace_id', flat=True)
        )
        if used_in - managed:
            raise PermissionDenied(
                'You need admin or editor access in every workspace that uses '
                'this tag to change or delete it.'
            )

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        name = serializer.validated_data['name']

        if Tag.objects.filter(name__iexact=name).exists():
            return Response({'detail': DUPLICATE_MESSAGE}, status=status.HTTP_409_CONFLICT)

        try:
            with transaction.atomic():
                tag = serializer.save(created_by=request.user)
        except IntegrityError:
            return Response({'detail': DUPLICATE_MESSAGE}, status=status.HTTP_409_CONFLICT)

        return Response(self.get_serializer(tag).data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop('partial', False)
        tag = self.get_object()
        self._check_can_manage(tag)

        serializer = self.get_serializer(tag, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        name = serializer.validated_data.get('name')

        if name and Tag.objects.filter(name__iexact=name).exclude(pk=tag.pk).exists():
            return Response({'detail': DUPLICATE_MESSAGE}, status=status.HTTP_409_CONFLICT)

        try:
            with transaction.atomic():
                serializer.save()
        except IntegrityError:
            return Response({'detail': DUPLICATE_MESSAGE}, status=status.HTTP_409_CONFLICT)

        return Response(serializer.data)

    def perform_destroy(self, instance):
        self._check_can_manage(instance)
        instance.delete()

    @action(detail=False, methods=['get'], url_path='popular')
    def popular(self, request):
        """Most used tags (annotate + Count). ?limit=5 (max 50)."""
        try:
            limit = max(1, min(int(request.query_params.get('limit', 5)), 50))
        except ValueError:
            limit = 5
        tags = self.get_queryset().filter(document_count__gt=0).order_by(
            '-document_count', 'name'
        )[:limit]
        return Response(self.get_serializer(tags, many=True).data)