from django.db import IntegrityError, transaction
from django.db.models import Count, Sum
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import MethodNotAllowed
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet

from collabdocs.models import AuditLog, Document, Workspace, WorkspaceMember
from collabdocs.permissions import IsWorkspaceAdmin, IsWorkspaceMember
from collabdocs.serializers.workspaces import (
    WorkspaceMemberCreateSerializer,
    WorkspaceMemberSerializer,
    WorkspaceSerializer,
)
from collabdocs.middleware import set_audit_actor


class WorkspaceViewSet(ModelViewSet):
    serializer_class = WorkspaceSerializer
    lookup_field = 'id'
    http_method_names = ['get', 'post', 'put', 'patch', 'delete', 'head', 'options']
    lookup_value_regex = (
        r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-'
        r'[0-9a-fA-F]{4}-[0-9a-fA-F]{12}'
    )

    def get_permissions(self):
        if self.action == 'create':
            permission_classes = [IsAuthenticated]
        elif (
            self.action == 'members'
            and self.request.method in ('POST', 'PUT', 'PATCH', 'DELETE')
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
            .select_related('owner')
            .prefetch_related('members')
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
            set_audit_actor(request.user)
            workspace = serializer.save(owner=request.user)
            workspace._audit_actor = request.user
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

    @action(
        detail=True,
        methods=['get', 'post', 'put', 'patch', 'delete'],
        url_path='members',
    )
    def members(self, request, id=None):
        workspace = self.get_object()

        if request.method == 'GET':
            members = workspace.members.select_related('user')
            serializer = WorkspaceMemberSerializer(members, many=True)
            return Response(serializer.data)

        if request.method == 'DELETE':
            user_id = request.data.get('user')
            if not user_id:
                return Response(
                    {'detail': 'A user UUID is required.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            try:
                member = workspace.members.select_related('user').get(user_id=user_id)
            except WorkspaceMember.DoesNotExist:
                return Response(
                    {'detail': 'Workspace membership not found.'},
                    status=status.HTTP_404_NOT_FOUND,
                )
            if member.user_id == workspace.owner_id:
                return Response(
                    {'detail': 'The workspace owner cannot be removed.'},
                    status=status.HTTP_409_CONFLICT,
                )
            with transaction.atomic():
                object_id = str(member.pk)
                member.delete()
                AuditLog.objects.create(
                    actor=request.user,
                    action='workspace_member_removed',
                    model_name='WorkspaceMember',
                    object_id=object_id,
                )
            return Response(status=status.HTTP_204_NO_CONTENT)

        if request.method in ('PUT', 'PATCH'):
            user_id = request.data.get('user')
            if not user_id:
                return Response(
                    {'detail': 'A user UUID is required.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            try:
                member = workspace.members.select_related('user').get(user_id=user_id)
            except WorkspaceMember.DoesNotExist:
                return Response(
                    {'detail': 'Workspace membership not found.'},
                    status=status.HTTP_404_NOT_FOUND,
                )
            if member.user_id == workspace.owner_id:
                return Response(
                    {'detail': 'The workspace owner role cannot be changed.'},
                    status=status.HTTP_409_CONFLICT,
                )
            serializer = WorkspaceMemberCreateSerializer(
                member,
                data=request.data,
                partial=request.method == 'PATCH',
            )
            serializer.is_valid(raise_exception=True)
            with transaction.atomic():
                set_audit_actor(request.user)
                member = serializer.save(workspace=workspace)
                member._audit_actor = request.user
            return Response(WorkspaceMemberSerializer(member).data)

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
                set_audit_actor(request.user)
                member = serializer.save(workspace=workspace)
                member._audit_actor = request.user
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
