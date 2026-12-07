import uuid

from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from collabdocs.models import (
    AuditLog,
    Comment,
    Document,
    DocumentVersion,
    Tag,
    User,
    Workspace,
    WorkspaceMember,
)
from collabdocs.serializers.documents import (
    CommentSerializer,
    DocumentSerializer,
    TagSerializer,
)


class ModelAndSerializerTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            username='owner',
            email='owner@example.com',
            phone='1111111111',
            password='Strong-pass-123',
        )
        self.workspace = Workspace.objects.create(
            name='Engineering',
            owner=self.owner,
        )
        WorkspaceMember.objects.create(
            workspace=self.workspace,
            user=self.owner,
            role=WorkspaceMember.Role.ADMIN,
        )
        self.document = Document.objects.create(
            title='Architecture',
            content='Initial content',
            workspace=self.workspace,
            created_by=self.owner,
            status=Document.Status.DRAFT,
        )

    def test_eight_models_have_uuid_primary_keys_and_text_choices(self):
        model_classes = (
            User,
            Workspace,
            WorkspaceMember,
            Document,
            DocumentVersion,
            Comment,
            Tag,
            AuditLog,
        )
        for model in model_classes:
            pk = model._meta.pk
            self.assertTrue(pk.primary_key)
            self.assertIn(pk.get_internal_type(), ('UUIDField',))

        self.assertEqual(
            set(WorkspaceMember.Role.values),
            {'admin', 'editor', 'viewer'},
        )
        self.assertEqual(
            set(Document.Status.values),
            {'draft', 'published', 'archived'},
        )

    def test_document_version_is_integral_and_unique(self):
        self.assertEqual(self.document.version_counter, 1)
        self.assertEqual(self.document.versions.count(), 1)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                DocumentVersion.objects.create(
                    document=self.document,
                    content='Duplicate',
                    version_number=1,
                    saved_by=self.owner,
                )

    def test_document_save_updates_counter_and_version_in_one_transaction(self):
        self.document.content = 'Updated content'
        self.document.save()

        self.document.refresh_from_db()
        self.assertEqual(self.document.version_counter, 2)
        self.assertEqual(
            set(self.document.versions.values_list('version_number', flat=True)),
            {1, 2},
        )

    def test_serializer_method_fields_are_meaningful(self):
        comment = Comment.objects.create(
            document=self.document,
            author=self.owner,
            content='Useful comment',
        )
        tag = Tag.objects.create(name='backend')
        tag.documents.add(self.document)

        document_data = DocumentSerializer(self.document).data
        comment_data = CommentSerializer(comment).data
        tag_data = TagSerializer(tag).data

        self.assertTrue(document_data['is_published'] is False)
        self.assertEqual(document_data['tag_count'], 1)
        self.assertEqual(comment_data['reply_count'], 0)
        self.assertEqual(comment_data['author_name'], 'owner')
        self.assertEqual(tag_data['document_count'], 1)


class ApiAuditTests(APITestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            username='owner',
            email='owner@example.com',
            phone='1111111111',
            password='Strong-pass-123',
        )
        self.member = User.objects.create_user(
            username='member',
            email='member@example.com',
            phone='2222222222',
            password='Strong-pass-123',
        )
        self.workspace = Workspace.objects.create(
            name='Team',
            owner=self.owner,
        )
        WorkspaceMember.objects.create(
            workspace=self.workspace,
            user=self.owner,
            role=WorkspaceMember.Role.ADMIN,
        )
        self.member_membership = WorkspaceMember.objects.create(
            workspace=self.workspace,
            user=self.member,
            role=WorkspaceMember.Role.VIEWER,
        )
        self.document = Document.objects.create(
            title='Launch Plan',
            content='Initial',
            workspace=self.workspace,
            created_by=self.owner,
            status=Document.Status.DRAFT,
        )
        self.client.force_authenticate(self.owner)

    def test_middleware_and_document_delete_audit(self):
        response = self.client.get(
            reverse('document-detail', kwargs={'id': self.document.id})
        )
        self.assertIn('X-Request-ID', response)

        document_id = str(self.document.id)
        response = self.client.delete(
            reverse('document-detail', kwargs={'id': self.document.id})
        )
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertTrue(
            AuditLog.objects.filter(
                action='document_deleted',
                model_name='Document',
                object_id=document_id,
                actor=self.owner,
            ).exists()
        )

    def test_comment_create_edit_delete_audit(self):
        url = reverse('document-comments', kwargs={'id': self.document.id})
        response = self.client.post(url, {'content': 'Ship this'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        comment = Comment.objects.get(pk=response.data['id'])

        detail_url = reverse('comment-detail', kwargs={'id': comment.id})
        response = self.client.patch(detail_url, {'content': 'Edited'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        response = self.client.delete(detail_url)
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)

        actions = set(
            AuditLog.objects.filter(model_name='Comment').values_list(
                'action',
                flat=True,
            )
        )
        self.assertIn('comment_created', actions)
        self.assertIn('comment_updated', actions)
        self.assertIn('comment_deleted', actions)

    def test_tag_create_rename_delete_audit(self):
        create_url = reverse('tag-list')
        response = self.client.post(create_url, {'name': 'Research'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        tag = Tag.objects.get(pk=response.data['id'])

        detail_url = reverse('tag-detail', kwargs={'id': tag.id})
        response = self.client.patch(detail_url, {'name': 'Planning'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        response = self.client.delete(detail_url)
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)

        actions = set(AuditLog.objects.filter(model_name='Tag').values_list('action', flat=True))
        self.assertIn('tag_created', actions)
        self.assertIn('tag_renamed', actions)
        self.assertIn('tag_deleted', actions)

    def test_workspace_membership_role_change_and_removal_audit(self):
        url = reverse('workspace-members', kwargs={'id': self.workspace.id})
        response = self.client.patch(
            url,
            {'user': str(self.member.id), 'role': WorkspaceMember.Role.EDITOR},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.member_membership.refresh_from_db()
        self.assertEqual(self.member_membership.role, WorkspaceMember.Role.EDITOR)

        response = self.client.delete(
            url,
            {'user': str(self.member.id)},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)

        actions = set(
            AuditLog.objects.filter(model_name='WorkspaceMember').values_list(
                'action',
                flat=True,
            )
        )
        self.assertIn('workspace_member_role_changed', actions)
        self.assertIn('workspace_member_removed', actions)

    def test_stats_summary_and_search_queries(self):
        Comment.objects.create(
            document=self.document,
            author=self.owner,
            content='Visible comment',
        )
        stats = self.client.get(
            reverse('document-stats', kwargs={'id': self.document.id})
        )
        self.assertEqual(stats.status_code, status.HTTP_200_OK)
        self.assertEqual(stats.data['comment_count'], 1)

        summary = self.client.get(
            reverse('workspace-summary', kwargs={'id': self.workspace.id})
        )
        self.assertEqual(summary.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(summary.data['document_count'], 1)

        search = self.client.get(
            reverse('document-list'),
            {'search': 'launch'},
        )
        self.assertEqual(search.status_code, status.HTTP_200_OK)
