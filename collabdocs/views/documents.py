from uuid import UUID

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Max, Q
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import APIException, NotFound, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet

from collabdocs.filters import DocumentFilter
from collabdocs.models import Document, Tag, User, WorkspaceMember
from collabdocs.permissions import (
    IsWorkspaceEditorOrAdmin,
    IsWorkspaceMember,
)
from collabdocs.serializers.documents import (
    DocumentSerializer,
    DocumentTagsInputSerializer,
    DocumentVersionSerializer,
)


class SimulatedVersionFailure(APIException):
    """Only raised on purpose, for the atomic-rollback demo (DEBUG only)."""

    status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
    default_detail = (
        'Simulated failure while saving the document version. '
        'The whole save was rolled back.'
    )
    default_code = 'simulated_version_failure'


class DocumentViewSet(ModelViewSet):
    serializer_class = DocumentSerializer
    lookup_field = 'id'
    lookup_value_regex = (
        r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-'
        r'[0-9a-fA-F]{4}-[0-9a-fA-F]{12}'
    )
    filter_backends = [DjangoFilterBackend]
    filterset_class = DocumentFilter
    http_method_names = [
        'get', 'post', 'put', 'patch', 'delete', 'head', 'options',
    ]

    # ------------------------------------------------------------------ #
    # permissions / queryset
    # ------------------------------------------------------------------ #
    def get_permissions(self):
        write_actions = ('create', 'update', 'partial_update', 'destroy')
        if self.action in write_actions or (
            self.action == 'tags' and self.request.method in ('POST', 'DELETE')
        ):
            permission_classes = [IsAuthenticated, IsWorkspaceEditorOrAdmin]
        elif self.action in ('retrieve', 'versions', 'stats', 'tags'):
            permission_classes = [IsAuthenticated, IsWorkspaceMember]
        else:  # list, summary
            permission_classes = [IsAuthenticated]
        return [permission() for permission in permission_classes]

    def _workspace_ids(self):
        """IDs of every workspace the current user belongs to (values_list)."""
        return WorkspaceMember.objects.filter(
            user=self.request.user
        ).values_list('workspace_id', flat=True)

    def get_queryset(self):
        if not self.request.user.is_authenticated:
            return Document.objects.none()
        return (
            Document.objects.filter(workspace_id__in=self._workspace_ids())
            .select_related('workspace', 'created_by')
            .prefetch_related('tags')
            .annotate(
                version_count=Count('versions', distinct=True),
                comment_count=Count('comments', distinct=True),
            )
            .order_by('-updated_at')
        )

    # ------------------------------------------------------------------ #
    # create / update / delete (all atomic)
    # ------------------------------------------------------------------ #
    def perform_create(self, serializer):
        workspace = serializer.validated_data['workspace']
        # Viewers and non-members are rejected here (403).
        self.check_object_permissions(self.request, workspace)
        with transaction.atomic():
            # Document.save() writes the DocumentVersion in the same transaction.
            serializer.save(created_by=self.request.user)
            self._maybe_simulate_failure()

    def perform_update(self, serializer):
        with transaction.atomic():
            # Optional: lets models.py record WHO saved this version.
            serializer.instance._saved_by = self.request.user
            serializer.save()
            self._maybe_simulate_failure()

    def _maybe_simulate_failure(self):
        """Demo helper: send header  X-Simulate-Failure: version  (DEBUG only).

        Raised inside transaction.atomic(), so the document change AND its
        new DocumentVersion are rolled back together.
        """
        if (
            settings.DEBUG
            and self.request.headers.get('X-Simulate-Failure') == 'version'
        ):
            raise SimulatedVersionFailure()

    # ------------------------------------------------------------------ #
    # custom actions
    # ------------------------------------------------------------------ #
    @action(detail=True, methods=['get'], url_path='versions')
    def versions(self, request, id=None):
        document = self.get_object()
        versions = document.versions.select_related('saved_by').order_by(
            'version_number'
        )
        serializer = DocumentVersionSerializer(versions, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['get'], url_path='stats')
    def stats(self, request, id=None):
        document = self.get_object()
        contributor_count = User.objects.filter(
            Q(created_documents__id=document.id)
            | Q(saved_document_versions__document_id=document.id)
            | Q(comments__document_id=document.id)
        ).aggregate(count=Count('id', distinct=True))['count']

        return Response(
            {
                'version_count': document.version_count,
                'comment_count': document.comment_count,
                'tag_count': document.tags.count(),
                'contributor_count': contributor_count,
            }
        )

    @action(detail=False, methods=['get'], url_path='summary')
    def summary(self, request):
        """Analytics across all documents the user can see (aggregate/annotate)."""
        documents = Document.objects.filter(workspace_id__in=self._workspace_ids())

        workspace_id = request.query_params.get('workspace')
        if workspace_id:
            try:
                UUID(workspace_id)
            except ValueError as exc:
                raise ValidationError(
                    {'workspace': 'A valid workspace UUID is required.'}
                ) from exc
            documents = documents.filter(workspace_id=workspace_id)

        totals = documents.aggregate(
            total_documents=Count('id'),
            highest_version=Max('version_counter'),
        )
        by_status = {
            row['status']: row['count']
            for row in documents.values('status').annotate(count=Count('id'))
        }
        by_workspace = list(
            documents.values('workspace_id', 'workspace__name')
            .annotate(document_count=Count('id'))
            .order_by('-document_count')
        )
        most_edited = list(
            documents.annotate(version_count=Count('versions'))
            .order_by('-version_count', 'title')
            .values('id', 'title', 'version_count')[:5]
        )

        return Response(
            {
                'total_documents': totals['total_documents'],
                'highest_version_number': totals['highest_version'] or 0,
                'by_status': {
                    choice: by_status.get(choice, 0)
                    for choice in Document.Status.values
                },
                'by_workspace': [
                    {
                        'workspace': str(row['workspace_id']),
                        'workspace_name': row['workspace__name'],
                        'document_count': row['document_count'],
                    }
                    for row in by_workspace
                ],
                'most_edited': [
                    {
                        'id': str(row['id']),
                        'title': row['title'],
                        'version_count': row['version_count'],
                    }
                    for row in most_edited
                ],
            }
        )

    @action(detail=True, methods=['get', 'post', 'delete'], url_path='tags')
    def tags(self, request, id=None):
        document = self.get_object()

        if request.method == 'GET':
            return Response(
                list(document.tags.order_by('name').values_list('name', flat=True))
            )

        serializer = DocumentTagsInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        tag_names = serializer.validated_data['tags']

        if request.method == 'POST':
            with transaction.atomic():
                tags = []
                for name in tag_names:
                    tag = Tag.objects.filter(name__iexact=name).order_by('pk').first()
                    if tag is None:
                        tag, _ = Tag.objects.get_or_create(
                            name=name, defaults={'created_by': request.user}
                        )
                    tags.append(tag)
                document.tags.add(*tags)
        else:  # DELETE -> detach
            attached = {tag.name.casefold(): tag for tag in document.tags.all()}
            missing = [name for name in tag_names if name not in attached]
            if missing:
                raise NotFound(
                    'These tags are not attached to this document: '
                    + ', '.join(missing)
                )
            with transaction.atomic():
                document.tags.remove(*[attached[name] for name in tag_names])

        document = self.get_queryset().get(pk=document.pk)
        return Response(DocumentSerializer(document).data, status=status.HTTP_200_OK)