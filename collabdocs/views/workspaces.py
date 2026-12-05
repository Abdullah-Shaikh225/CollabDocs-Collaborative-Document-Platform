from django.db import IntegrityError, transaction
from django.db.models import Count, Sum
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import MethodNotAllowed
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet

from collabdocs.models import Document, Workspace, WorkspaceMember
from collabdocs.permissions import IsWorkspaceAdmin, IsWorkspaceMember
from collabdocs.serializers.workspaces import (
    WorkspaceMemberCreateSerializer,
    WorkspaceMemberSerializer,
    WorkspaceSerializer,
)


class WorkspaceViewSet(ModelViewSet):
    serializer_class = WorkspaceSerializer
    lookup_field = 'id'
    http_method_names = ['get', 'post', 'head', 'options']
    lookup_value_regex = (
        r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-'
        r'[0-9a-fA-F]{4}-[0-9a-fA-F]{12}'
    )

    def get_permissions(self):
        if self.action == 'create':
            permission_classes = [IsAuthenticated]
        elif (
            self.action == 'members'
            and self.request.method == 'POST'
        ):
            permission_classes = [IsAuthenticated, IsWorkspaceAdmin]
        else:
            permission_classes = [IsAuthenticated, IsWorkspaceMember]
        return [permission() for permission in permission_classes]

    def get_queryset(self):
        if not self.request.user.is_authenticated:
            return Workspace.objects.none()
        return (
            Workspace.objects.filter(members__user=self.request.user)
            .annotate(member_count=Count('members'))
            .distinct()
        )

    def list(self, request, *args, **kwargs):
        raise MethodNotAllowed(
            request.method,
            detail='Listing workspaces is not available.',
        )

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            workspace = serializer.save(owner=request.user)
            WorkspaceMember.objects.create(
                workspace=workspace,
                user=request.user,
                role=WorkspaceMember.Role.ADMIN,
            )
            workspace.member_count = 1

        headers = self.get_success_headers(serializer.data)
        return Response(
            serializer.data,
            status=status.HTTP_201_CREATED,
            headers=headers,
        )

    @action(detail=True, methods=['get', 'post'], url_path='members')
    def members(self, request, id=None):
        workspace = self.get_object()

        if request.method == 'GET':
            members = workspace.members.select_related('user')
            serializer = WorkspaceMemberSerializer(members, many=True)
            return Response(serializer.data)

        serializer = WorkspaceMemberCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.validated_data['user']

        if WorkspaceMember.objects.filter(workspace=workspace, user=user).exists():
            return Response(
                {'detail': 'This user is already a member of this workspace.'},
                status=status.HTTP_409_CONFLICT,
            )

        try:
            with transaction.atomic():
                member = serializer.save(workspace=workspace)
        except IntegrityError:
            if WorkspaceMember.objects.filter(
                workspace=workspace,
                user=user,
            ).exists():
                return Response(
                    {'detail': 'This user is already a member of this workspace.'},
                    status=status.HTTP_409_CONFLICT,
                )
            raise

        return Response(
            WorkspaceMemberSerializer(member).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=['get'], url_path='summary')
    def summary(self, request, id=None):
        workspace = self.get_object()
        document_summary = (
            Document.objects.filter(workspace=workspace)
            .annotate(comment_count=Count('comments'))
            .aggregate(
                document_count=Count('id'),
                total_comment_count=Sum('comment_count'),
            )
        )

        return Response(
            {
                'document_count': document_summary['document_count'],
                'member_count': workspace.member_count,
                'total_comment_count': document_summary['total_comment_count'] or 0,
            }
        )
