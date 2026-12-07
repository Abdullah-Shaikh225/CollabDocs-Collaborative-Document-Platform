from django.db.models.signals import post_save
from django.dispatch import receiver

from collabdocs.middleware import get_audit_actor
from collabdocs.models import Comment, Document, Tag, Workspace, WorkspaceMember
from collabdocs.models import AuditLog


def create_audit_log(actor, action, instance):
    return AuditLog.objects.create(
        actor=actor,
        action=action,
        model_name=instance.__class__.__name__,
        object_id=str(instance.pk),
    )


@receiver(post_save, sender=Document)
def audit_document_save(sender, instance, created, **kwargs):
    actor = getattr(instance, '_audit_actor', None) or get_audit_actor()
    create_audit_log(
        actor,
        'document_created' if created else 'document_updated',
        instance,
    )


@receiver(post_save, sender=Comment)
def audit_comment_save(sender, instance, created, **kwargs):
    actor = getattr(instance, '_audit_actor', None) or get_audit_actor()
    create_audit_log(
        actor,
        'comment_created' if created else 'comment_updated',
        instance,
    )


@receiver(post_save, sender=Tag)
def audit_tag_save(sender, instance, created, **kwargs):
    actor = getattr(instance, '_audit_actor', None) or get_audit_actor()
    create_audit_log(
        actor,
        'tag_created' if created else 'tag_renamed',
        instance,
    )


@receiver(post_save, sender=WorkspaceMember)
def audit_workspace_member_save(sender, instance, created, **kwargs):
    actor = getattr(instance, '_audit_actor', None) or get_audit_actor()
    create_audit_log(
        actor,
        'workspace_member_added' if created else 'workspace_member_role_changed',
        instance,
    )


@receiver(post_save, sender=Workspace)
def audit_workspace_save(sender, instance, created, **kwargs):
    actor = getattr(instance, '_audit_actor', None) or get_audit_actor()
    create_audit_log(
        actor,
        'workspace_created' if created else 'workspace_updated',
        instance,
    )