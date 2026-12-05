from django.urls import path
from rest_framework.routers import DefaultRouter
from rest_framework.authtoken.views import obtain_auth_token

from collabdocs.views.users import UserViewSet
from collabdocs.views.workspaces import WorkspaceViewSet
from collabdocs.views.documents import DocumentViewSet


router = DefaultRouter()
router.register('users', UserViewSet, basename='user')
router.register('workspaces', WorkspaceViewSet, basename='workspace')
router.register('documents', DocumentViewSet, basename='document')

urlpatterns = [
    path('token/', obtain_auth_token, name='api_token'),
] + router.urls
