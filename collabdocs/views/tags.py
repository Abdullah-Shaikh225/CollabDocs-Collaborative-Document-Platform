from django.db import IntegrityError, transaction
from django.db.models import Count
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet

from collabdocs.models import AuditLog, Tag
from collabdocs.serializers.documents import TagSerializer
from collabdocs.middleware import set_audit_actor


class TagViewSet(ModelViewSet):
    serializer_class = TagSerializer
    queryset = Tag.objects.annotate(document_count=Count('documents', distinct=True))
    lookup_field = 'id'
    lookup_value_regex = (
        r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-'
        r'[0-9a-fA-F]{4}-[0-9a-fA-F]{12}'
    )
    permission_classes = [IsAuthenticated]

    def perform_create(self, serializer):
        set_audit_actor(self.request.user)
        tag = serializer.save()
        tag._audit_actor = self.request.user

    def perform_update(self, serializer):
        set_audit_actor(self.request.user)
        tag = serializer.save()
        tag._audit_actor = self.request.user

    def perform_destroy(self, instance):
        object_id = str(instance.pk)
        with transaction.atomic():
            instance.delete()
            AuditLog.objects.create(
                actor=self.request.user,
                action='tag_deleted',
                model_name='Tag',
                object_id=object_id,
            )
