from rest_framework.exceptions import MethodNotAllowed
from rest_framework.permissions import AllowAny
from rest_framework.viewsets import ModelViewSet

from collabdocs.models import User
from collabdocs.serializers.users import UserSerializer


class UserViewSet(ModelViewSet):
    queryset = User.objects.all()
    serializer_class = UserSerializer
    lookup_field = 'id'
    http_method_names = ['get', 'post', 'head', 'options']
    lookup_value_regex = (
        r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-'
        r'[0-9a-fA-F]{4}-[0-9a-fA-F]{12}'
    )

    def get_permissions(self):
        if self.action == 'create':
            return [AllowAny()]
        return super().get_permissions()

    def list(self, request, *args, **kwargs):
        raise MethodNotAllowed(
            request.method,
            detail='Listing users is not available.',
        )
