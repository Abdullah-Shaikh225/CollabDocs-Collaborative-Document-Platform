from rest_framework.permissions import SAFE_METHODS, BasePermission

from collabdocs.models import Workspace, WorkspaceMember


def _workspace_for(obj):
    if isinstance(obj, Workspace):
        return obj
    return getattr(obj, 'workspace', None)


def _membership_for(user, workspace):
    if not getattr(user, 'is_authenticated', False) or workspace is None:
        return None
    return WorkspaceMember.objects.filter(
        workspace=workspace,
        user=user,
    ).first()


class IsWorkspaceMember(BasePermission):
    message = 'You must be a member of this workspace.'

    def has_permission(self, request, view):
        return bool(getattr(request.user, 'is_authenticated', False))

    def has_object_permission(self, request, view, obj):
        workspace = _workspace_for(obj)
        return _membership_for(request.user, workspace) is not None


class IsWorkspaceAdmin(IsWorkspaceMember):
    message = 'Only workspace admins can manage members.'

    def has_object_permission(self, request, view, obj):
        membership = _membership_for(request.user, _workspace_for(obj))
        return bool(
            membership
            and membership.role == WorkspaceMember.Role.ADMIN
        )


class IsWorkspaceEditorOrAdmin(IsWorkspaceMember):
    message = 'Only workspace admins and editors can modify documents.'

    def has_object_permission(self, request, view, obj):
        membership = _membership_for(request.user, _workspace_for(obj))
        return bool(
            membership
            and membership.role
            in (WorkspaceMember.Role.ADMIN, WorkspaceMember.Role.EDITOR)
        )

class CanAccessComment(IsWorkspaceMember):
    """Object-level rules for comments (a comment's workspace is its document's).

    - any member of the workspace can read comments
    - only the author can edit a comment
    - only the author or a workspace admin can delete a comment
    """

    def has_object_permission(self, request, view, obj):
        membership = _membership_for(request.user, obj.document.workspace)
        if membership is None:
            self.message = 'You must be a member of this workspace.'
            return False
        if request.method in SAFE_METHODS:
            return True

        is_author = obj.author_id == request.user.id
        if request.method == 'DELETE':
            if is_author or membership.role == WorkspaceMember.Role.ADMIN:
                return True
            self.message = (
                'Only the comment author or a workspace admin can delete this comment.'
            )
            return False

        if is_author:
            return True
        self.message = 'You can only edit your own comments.'
        return False