from uuid import UUID

from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import MethodNotAllowed, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet

from collabdocs.models import Document, Tag, User
from collabdocs.models import AuditLog, Comment
from collabdocs.permissions import (
    IsWorkspaceEditorOrAdmin,
    IsWorkspaceMember,
)
from collabdocs.middleware import set_audit_actor
from collabdocs.serializers.documents import (
    CommentSerializer,
    DocumentSerializer,
    DocumentTagsInputSerializer,
    DocumentVersionSerializer,
)


class DocumentViewSet(ModelViewSet):
    serializer_class = DocumentSerializer
    lookup_field = 'id'
    http_method_names = ['get', 'post', 'put', 'patch', 'delete', 'head', 'options']
    lookup_value_regex = (
        r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-'
        r'[0-9a-fA-F]{4}-[0-9a-fA-F]{12}'
    )

    def get_permissions(self):
        if self.action in ('create', 'update', 'partial_update', 'tags', 'destroy'):
            permission_classes = [IsAuthenticated, IsWorkspaceEditorOrAdmin]
        elif self.action == 'comments':
            if self.request.method in ('GET', 'POST'):
                permission_classes = [IsAuthenticated, IsWorkspaceMember]
            else:
                permission_classes = [IsAuthenticated, IsWorkspaceEditorOrAdmin]
        elif self.action in ('versions', 'stats'):
            permission_classes = [IsAuthenticated, IsWorkspaceMember]
        else:
            permission_classes = [IsAuthenticated, IsWorkspaceEditorOrAdmin]
        return [permission() for permission in permission_classes]

    def get_queryset(self):
        if not self.request.user.is_authenticated:
            return Document.objects.none()
        return (
            Document.objects.filter(
                workspace__members__user=self.request.user,
            )
            .select_related('workspace', 'created_by')
            .prefetch_related('tags')
            .annotate(
                version_count=Count('versions', distinct=True),
                comment_count=Count('comments', distinct=True),
            )
            .order_by('-updated_at')
        )

    def filter_queryset(self, queryset):
        if self.action != 'list':
            return queryset

        params = self.request.query_params
        workspace_id = params.get('workspace')
        if workspace_id:
            try:
                UUID(workspace_id)
            except (TypeError, ValueError) as exc:
                raise ValidationError(
                    {'workspace': 'A valid workspace UUID is required.'}
                ) from exc
            queryset = queryset.filter(workspace_id=workspace_id)

        document_status = params.get('status')
        if document_status:
            if document_status not in Document.Status.values:
                valid_statuses = ', '.join(Document.Status.values)
                raise ValidationError(
                    {'status': f'Choose one of: {valid_statuses}.'}
                )
            queryset = queryset.filter(status=document_status)

        tag_name = params.get('tag_name')
        if tag_name:
            queryset = queryset.filter(tags__name__iexact=tag_name)

        search_terms = params.get('search', '').split()
        if search_terms:
            title_query = Q()
            for term in search_terms:
                title_query |= Q(title__icontains=term)
            queryset = queryset.filter(title_query)

        return queryset.distinct().order_by('-updated_at')

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)
        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data)

    def retrieve(self, request, *args, **kwargs):
        raise MethodNotAllowed(
            request.method,
            detail='Retrieving a document directly is not available.',
        )

    def perform_create(self, serializer):
        workspace = serializer.validated_data['workspace']
        self.check_object_permissions(self.request, workspace)
        try:
            with transaction.atomic():
                set_audit_actor(self.request.user)
                document = serializer.save(created_by=self.request.user)
                document._audit_actor = self.request.user
        except IntegrityError as exc:
            raise ValidationError(
                {'detail': 'Could not create document because of a database conflict.'}
            ) from exc

    def perform_update(self, serializer):
        try:
            with transaction.atomic():
                set_audit_actor(self.request.user)
                document = serializer.instance
                if document is not None:
                    document._version_saved_by = self.request.user
                document = serializer.save()
                document._audit_actor = self.request.user
        except IntegrityError as exc:
            raise ValidationError(
                {'detail': 'Could not update document because of a database conflict.'}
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
        return Response(status=status.HTTP_204_NO_CONTENT)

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
                'contributor_count': contributor_count,
            }
        )

    @action(detail=True, methods=['post'], url_path='tags')
    def tags(self, request, id=None):
        document = self.get_object()
        serializer = DocumentTagsInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        tag_names = serializer.validated_data['tags']

        try:
            with transaction.atomic():
                tags = []
                for name in tag_names:
                    tag = Tag.objects.filter(name__iexact=name).order_by('pk').first()
                    if tag is None:
                        tag = Tag(name=name)
                        tag._audit_actor = request.user
                        tag.save()
                    tags.append(tag)
                document.tags.add(*tags)
        except IntegrityError as exc:
            raise ValidationError(
                {'detail': 'Could not add tags because of a database conflict.'}
            ) from exc

        return Response(
            DocumentSerializer(document).data,
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=['get', 'post'], url_path='comments')
    def comments(self, request, id=None):
        document = self.get_object()
        if request.method == 'GET':
            comments = (
                document.comments.select_related('author', 'parent')
                .prefetch_related('replies')
                .annotate(reply_count=Count('replies', distinct=True))
                .order_by('-created_at')
            )
            search = request.query_params.get('search')
            if search:
                comments = comments.filter(
                    Q(content__icontains=search)
                    | Q(author__username__icontains=search)
                )
            return Response(CommentSerializer(comments, many=True).data)

        serializer = CommentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        parent = serializer.validated_data.get('parent')
        if parent is not None and parent.document_id != document.id:
            raise ValidationError(
                {'parent': 'The parent comment must belong to this document.'}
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
