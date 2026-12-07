from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver

from collabdocs.models import AuditLog, Document


@receiver(pre_save, sender=Document)
def remember_create_or_update(sender, instance, **kwargs):
    """Decide created vs updated BEFORE the save.

    Django sets instance._state.adding = False as soon as the row is written,
    so by the time post_save runs it is always False. Reading it here, in
    pre_save, is the only place it still tells us the truth.
    """
    instance._audit_action = 'created' if instance._state.adding else 'updated'


@receiver(post_save, sender=Document)
def write_document_audit_log(sender, instance, created, raw=False, **kwargs):
    """One AuditLog row per Document save.

    Document.save() runs inside transaction.atomic(), and post_save is sent
    inside that same block, so this row is committed or rolled back together
    with the document and its DocumentVersion.
    """
    if raw:  # loaddata fixtures
        return

    action = getattr(instance, '_audit_action', 'created' if created else 'updated')
    # The view sets _saved_by to the user making the request, so an update
    # by an editor is attributed to the editor. Falls back to created_by.
    actor = getattr(instance, '_saved_by', None) or instance.created_by

    AuditLog.objects.create(
        actor=actor,
        action=action,
        model_name='Document',
        object_id=str(instance.pk),
    )