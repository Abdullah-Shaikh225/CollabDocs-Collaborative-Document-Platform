from django.db import transaction
from django.db.models import Count
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet

from collabdocs.filters import CommentFilter
from collabdocs.models import Comment, WorkspaceMember
from collabdocs.permissions import CanAccessComment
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

    def get_queryset(self):
        if not self.request.user.is_authenticated:
            return Comment.objects.none()
        # values_list: only the workspace IDs are needed here.
        workspace_ids = WorkspaceMember.objects.filter(
            user=self.request.user
        ).values_list('workspace_id', flat=True)
        return (
            Comment.objects.filter(document__workspace_id__in=workspace_ids)
            .select_related('author', 'document__workspace')
            .annotate(reply_count=Count('replies'))
            .order_by('created_at')
        )

    def perform_create(self, serializer):
        serializer.save(author=self.request.user)

    def perform_destroy(self, instance):
        """Deleting a comment deletes its whole thread of replies too, so
        replies never turn into confusing top-level comments."""
        with transaction.atomic():
            thread_ids = [instance.id]
            frontier = [instance.id]
            while frontier:
                frontier = list(
                    Comment.objects.filter(parent_id__in=frontier).values_list(
                        'id', flat=True
                    )
                )
                thread_ids.extend(frontier)
            Comment.objects.filter(id__in=thread_ids).delete()

    @action(detail=True, methods=['get'], url_path='replies')
    def replies(self, request, id=None):
        """Direct replies to one comment."""
        comment = self.get_object()
        replies = self.get_queryset().filter(parent=comment)
        return Response(self.get_serializer(replies, many=True).data)