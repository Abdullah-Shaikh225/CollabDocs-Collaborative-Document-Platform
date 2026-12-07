from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.core.exceptions import PermissionDenied
from django.db.models import F

from .models import (
    AuditLog,
    Comment,
    Document,
    DocumentVersion,
    Tag,
    User,
    Workspace,
    WorkspaceMember,
)


@admin.register(User)
class CollabDocsUserAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (
        ('CollabDocs', {'fields': ('phone', 'id', 'created_at')}),
    )
    add_fieldsets = UserAdmin.add_fieldsets + (
        (
            'CollabDocs',
            {'fields': ('first_name', 'last_name', 'email', 'phone')},
        ),
    )
    list_display = (
        'username',
        'email',
        'first_name',
        'last_name',
        'phone',
        'is_staff',
        'is_active',
    )
    list_filter = ('is_staff', 'is_active', 'is_superuser', 'groups')
    search_fields = ('username', 'email', 'first_name', 'last_name', 'phone')
    readonly_fields = ('id', 'created_at', 'last_login', 'date_joined')


@admin.register(Workspace)
class WorkspaceAdmin(admin.ModelAdmin):
    list_display = ('name', 'owner', 'is_active', 'created_at')
    list_filter = ('is_active', 'created_at')
    search_fields = ('name', 'owner__email', 'owner__username')
    readonly_fields = ('id', 'owner', 'created_at')


@admin.register(WorkspaceMember)
class WorkspaceMemberAdmin(admin.ModelAdmin):
    list_display = ('workspace', 'user', 'role', 'joined_at')
    list_filter = ('role', 'workspace', 'joined_at')
    search_fields = (
        'workspace__name',
        'user__email',
        'user__username',
    )
    readonly_fields = ('id', 'joined_at')

    def get_readonly_fields(self, request, obj=None):
        readonly_fields = list(super().get_readonly_fields(request, obj))
        if obj and obj.user_id == obj.workspace.owner_id:
            readonly_fields.extend(('workspace', 'user', 'role'))
        return tuple(readonly_fields)

    def has_delete_permission(self, request, obj=None):
        if obj and obj.user_id == obj.workspace.owner_id:
            return False
        return super().has_delete_permission(request, obj)

    def delete_model(self, request, obj):
        if obj.user_id == obj.workspace.owner_id:
            raise PermissionDenied('A workspace owner cannot be removed.')
        super().delete_model(request, obj)

    def delete_queryset(self, request, queryset):
        if queryset.filter(user_id=F('workspace__owner_id')).exists():
            raise PermissionDenied('A workspace owner cannot be removed.')
        super().delete_queryset(request, queryset)


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    list_display = ('title', 'workspace', 'created_by', 'status', 'updated_at')
    list_filter = ('status', 'workspace', 'updated_at')
    search_fields = ('title', 'content', 'workspace__name', 'created_by__email')
    readonly_fields = ('id', 'updated_at')

    def save_model(self, request, obj, form, change):
        obj._version_saved_by = request.user
        obj._audit_actor = request.user
        super().save_model(request, obj, form, change)


@admin.register(DocumentVersion)
class DocumentVersionAdmin(admin.ModelAdmin):
    list_display = ('document', 'version_number', 'saved_by', 'saved_at')
    list_filter = ('saved_at', 'document')
    search_fields = ('document__title', 'saved_by__email', 'content')
    readonly_fields = ('id', 'saved_at')


@admin.register(Comment)
class CommentAdmin(admin.ModelAdmin):
    list_display = ('document', 'author', 'parent', 'created_at')
    list_filter = ('created_at', 'document')
    search_fields = ('content', 'document__title', 'author__email')
    readonly_fields = ('id', 'created_at')


@admin.register(Tag)
class TagAdmin(admin.ModelAdmin):
    list_display = ('name',)
    list_filter = ('documents',)
    search_fields = ('name', 'documents__title')
    readonly_fields = ('id',)


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ('action', 'model_name', 'object_id', 'actor', 'timestamp')
    list_filter = ('action', 'model_name', 'timestamp')
    search_fields = ('action', 'model_name', 'object_id', 'actor__email')
    readonly_fields = ('id', 'timestamp')
