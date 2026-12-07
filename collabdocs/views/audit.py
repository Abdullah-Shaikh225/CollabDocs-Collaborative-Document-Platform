from django.db.models import CharField, Q
from django.db.models.functions import Cast
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework.permissions import IsAuthenticated
from rest_framework.viewsets import ReadOnlyModelViewSet

from collabdocs.filters import AuditLogFilter
from collabdocs.models import AuditLog, Document, WorkspaceMember
from collabdocs.serializers.audit import AuditLogSerializer


class AuditLogViewSet(ReadOnlyModelViewSet):
    """Read-only. Who can see which log:
    - staff users: everything
    - workspace admins: logs about documents in the workspaces they administer
    - everyone else: only the actions they performed themselves
    """

    serializer_class = AuditLogSerializer
    permission_classes = [IsAuthenticated]
    lookup_field = 'id'
    lookup_value_regex = (
        r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-'
        r'[0-9a-fA-F]{4}-[0-9a-fA-F]{12}'
    )
    filter_backends = [DjangoFilterBackend]
    filterset_class = AuditLogFilter

    def get_queryset(self):
        user = self.request.user
        logs = AuditLog.objects.select_related('actor').order_by('-timestamp')
        if not user.is_authenticated:
            return AuditLog.objects.none()
        if user.is_staff:
            return logs

        administered = WorkspaceMember.objects.filter(
            user=user, role=WorkspaceMember.Role.ADMIN
        ).values_list('workspace_id', flat=True)
        # AuditLog.object_id is text, so compare it with the document ids as text.
        document_ids = (
            Document.objects.filter(workspace_id__in=administered)
            .annotate(id_text=Cast('id', CharField()))
            .values_list('id_text', flat=True)
        )
        return logs.filter(
            Q(actor=user) | Q(model_name='Document', object_id__in=document_ids)
        )