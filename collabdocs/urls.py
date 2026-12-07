
from django.urls import path
from rest_framework.routers import DefaultRouter
from rest_framework.authtoken.views import obtain_auth_token

from collabdocs.views.users import UserViewSet
from collabdocs.views.workspaces import WorkspaceViewSet
from collabdocs.views.documents import DocumentViewSet
from collabdocs.views.comments import CommentViewSet
from collabdocs.views.tags import TagViewSet
from collabdocs.views.audit import AuditLogViewSet


router = DefaultRouter()

router.register('users', UserViewSet, basename='user')
router.register('workspaces', WorkspaceViewSet, basename='workspace')
router.register('documents', DocumentViewSet, basename='document')
router.register('comments', CommentViewSet, basename='comment')
router.register('tags', TagViewSet, basename='tag')
router.register('audit-logs', AuditLogViewSet, basename='audit-log')


urlpatterns = [
    path('token/', obtain_auth_token, name='api_token'),
] + router.urls
