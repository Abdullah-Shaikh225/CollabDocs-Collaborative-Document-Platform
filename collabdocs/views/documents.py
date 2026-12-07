
from uuid import UUID

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Count, Max, Q

from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import (
    APIException,
    MethodNotAllowed,
    NotFound,
    ValidationError,
)
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet

from collabdocs.models import (
    AuditLog,
    Comment,
    Document,
    Tag,
    User,
    WorkspaceMember,
)
from collabdocs.middleware import set_audit_actor
from collabdocs.permissions import (
    IsWorkspaceEditorOrAdmin,
    IsWorkspaceMember,
)
from collabdocs.serializers.comments import CommentSerializer
from collabdocs.serializers.documents import (
    DocumentSerializer,
    DocumentTagsInputSerializer,
    DocumentVersionSerializer,
)

from django_filters.rest_framework import DjangoFilterBackend
from collabdocs.filters import DocumentFilter


class SimulatedVersionFailure(APIException):
    """Used to demonstrate transaction rollback."""

    status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
    default_detail = (
        'Simulated failure while saving the document version. '
        'The whole save was rolled back.'
    )
    default_code = 'simulated_version_failure'


class DocumentViewSet(ModelViewSet):
    filter_backends = [DjangoFilterBackend]
    filterset_class = DocumentFilter

    serializer_class = DocumentSerializer
    lookup_field = 'id'

    lookup_value_regex = (
        r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-'
        r'[0-9a-fA-F]{4}-[0-9a-fA-F]{12}'
    )

    http_method_names = [
        'get', 'post', 'put', 'patch', 'delete', 'head', 'options',
    ]

    def get_permissions(self):
        if self.action in (
            'create', 'update', 'partial_update', 'destroy',
        ):
            permission_classes = [
                IsAuthenticated,
                IsWorkspaceEditorOrAdmin,
            ]

        elif self.action == 'tags':
            if self.request.method in ('POST', 'DELETE'):
                permission_classes = [
                    IsAuthenticated,
                    IsWorkspaceEditorOrAdmin,
                ]
            else:
                permission_classes = [
                    IsAuthenticated,
                    IsWorkspaceMember,
                ]

        elif self.action in ('versions', 'stats', 'comments'):
            permission_classes = [
                IsAuthenticated,
                IsWorkspaceMember,
            ]

        else:
            permission_classes = [
                IsAuthenticated,
                IsWorkspaceMember,
            ]

        return [
            permission() for permission in permission_classes
        ]

    def get_queryset(self):
        if not self.request.user.is_authenticated:
            return Document.objects.none()

        workspace_ids = WorkspaceMember.objects.filter(
            user=self.request.user
        ).values_list('workspace_id', flat=True)

        return (
            Document.objects.filter(
                workspace_id__in=workspace_ids
            )
            .select_related('workspace', 'created_by')
            .prefetch_related('tags')
            .annotate(
                version_count=Count('versions', distinct=True),
                comment_count=Count('comments', distinct=True),
            )
            .order_by('-updated_at')
        )


    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(
            self.get_queryset()
        )

        page = self.paginate_queryset(queryset)

        if page is not None:
            serializer = self.get_serializer(
                page,
                many=True,
            )
            return self.get_paginated_response(
                serializer.data
            )

        serializer = self.get_serializer(
            queryset,
            many=True,
        )

        return Response(serializer.data)


    def _maybe_simulate_failure(self):
        if (
            settings.DEBUG
            and self.request.headers.get(
                'X-Simulate-Failure'
            ) == 'version'
        ):
            raise SimulatedVersionFailure()

    def perform_create(self, serializer):
        workspace = serializer.validated_data['workspace']

        self.check_object_permissions(
            self.request,
            workspace,
        )

        try:
            with transaction.atomic():
                set_audit_actor(self.request.user)

                document = serializer.save(
                    created_by=self.request.user
                )

                document._audit_actor = self.request.user

                self._maybe_simulate_failure()

        except IntegrityError as exc:
            raise ValidationError(
                {
                    'detail': (
                        'Could not create document because of '
                        'a database conflict.'
                    )
                }
            ) from exc

    def perform_update(self, serializer):
        try:
            with transaction.atomic():
                set_audit_actor(self.request.user)

                document = serializer.instance
                document._version_saved_by = self.request.user

                document = serializer.save()
                document._audit_actor = self.request.user

                self._maybe_simulate_failure()

        except IntegrityError as exc:
            raise ValidationError(
                {
                    'detail': (
                        'Could not update document because of '
                        'a database conflict.'
                    )
                }
            ) from exc

    def destroy(self, request, *args, **kwargs):
        document = self.get_object()
        object_id = str(document.pk)

        with transaction.atomic():
            document.delete()

            AuditLog.objects.create(
                actor=request.user,
                action='document_deleted',
                model_name='Document',
                object_id=object_id,
            )

        return Response(
            status=status.HTTP_204_NO_CONTENT
        )

    @action(detail=True, methods=['get'], url_path='versions')
    def versions(self, request, id=None):
        document = self.get_object()

        versions = document.versions.select_related(
            'saved_by'
        ).order_by('version_number')

        serializer = DocumentVersionSerializer(
            versions,
            many=True,
        )

        return Response(serializer.data)

    @action(detail=True, methods=['get'], url_path='stats')
    def stats(self, request, id=None):
        document = self.get_object()

        contributor_count = User.objects.filter(
            Q(created_documents__id=document.id)
            | Q(saved_document_versions__document_id=document.id)
            | Q(comments__document_id=document.id)
        ).aggregate(
            count=Count('id', distinct=True)
        )['count']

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
        workspace_ids = WorkspaceMember.objects.filter(
            user=request.user
        ).values_list('workspace_id', flat=True)

        documents = Document.objects.filter(
            workspace_id__in=workspace_ids
        )

        workspace_id = request.query_params.get('workspace')

        if workspace_id:
            try:
                UUID(workspace_id)
            except (TypeError, ValueError) as exc:
                raise ValidationError(
                    {
                        'workspace': (
                            'A valid workspace UUID is required.'
                        )
                    }
                ) from exc

            documents = documents.filter(
                workspace_id=workspace_id
            )

        totals = documents.aggregate(
            total_documents=Count('id'),
            highest_version=Max('version_counter'),
        )

        by_status = {
            row['status']: row['count']
            for row in documents.values('status').annotate(
                count=Count('id')
            )
        }

        by_workspace = list(
            documents.values(
                'workspace_id',
                'workspace__name',
            )
            .annotate(document_count=Count('id'))
            .order_by('-document_count')
        )

        most_edited = list(
            documents.annotate(
                version_count=Count('versions')
            )
            .order_by('-version_count', 'title')
            .values(
                'id',
                'title',
                'version_count',
            )[:5]
        )

        return Response(
            {
                'total_documents': totals['total_documents'],
                'highest_version_number': (
                    totals['highest_version'] or 0
                ),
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

    @action(
        detail=True,
        methods=['get', 'post', 'delete'],
        url_path='tags',
    )
    def tags(self, request, id=None):
        document = self.get_object()

        if request.method == 'GET':
            return Response(
                list(
                    document.tags.order_by('name').values_list(
                        'name',
                        flat=True,
                    )
                )
            )

        serializer = DocumentTagsInputSerializer(
            data=request.data
        )
        serializer.is_valid(raise_exception=True)

        tag_names = serializer.validated_data['tags']

        if request.method == 'POST':
            with transaction.atomic():
                set_audit_actor(request.user)

                tags = []

                for name in tag_names:
                    tag = Tag.objects.filter(
                        name__iexact=name
                    ).order_by('pk').first()

                    if tag is None:
                        tag = Tag.objects.create(
                            name=name,
                            created_by=request.user,
                        )

                    tags.append(tag)

                document.tags.add(*tags)

        else:
            attached = {
                tag.name.casefold(): tag
                for tag in document.tags.all()
            }

            missing = [
                name for name in tag_names
                if name not in attached
            ]

            if missing:
                raise NotFound(
                    'These tags are not attached to this document: '
                    + ', '.join(missing)
                )

            with transaction.atomic():
                document.tags.remove(
                    *[attached[name] for name in tag_names]
                )

        document = self.get_queryset().get(
            pk=document.pk
        )

        return Response(
            DocumentSerializer(document).data,
            status=status.HTTP_200_OK,
        )

    @action(
        detail=True,
        methods=['get', 'post'],
        url_path='comments',
    )
    def comments(self, request, id=None):
        document = self.get_object()

        if request.method == 'GET':
            comments = (
                document.comments.select_related(
                    'author',
                    'parent',
                )
                .prefetch_related('replies')
                .annotate(
                    reply_count=Count(
                        'replies',
                        distinct=True,
                    )
                )
                .order_by('-created_at')
            )

            search = request.query_params.get('search')

            if search:
                comments = comments.filter(
                    Q(content__icontains=search)
                    | Q(author__username__icontains=search)
                )

            return Response(
                CommentSerializer(
                    comments,
                    many=True,
                ).data
            )

        comment_data = request.data.copy()
        comment_data['document'] = str(document.id)

        serializer = CommentSerializer(
            data=comment_data,
            context=self.get_serializer_context(),
        )
        serializer.is_valid(raise_exception=True)

        parent = serializer.validated_data.get('parent')

        if parent is not None and parent.document_id != document.id:
            raise ValidationError(
                {
                    'parent': (
                        'The parent comment must belong to this document.'
                    )
                }
            )

        with transaction.atomic():
            set_audit_actor(request.user)

            comment = serializer.save(
                document=document,
                author=request.user,
            )

            comment._audit_actor = request.user

        return Response(
            CommentSerializer(comment).data,
            status=status.HTTP_201_CREATED,
        )
