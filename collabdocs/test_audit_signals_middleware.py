import io
from contextlib import redirect_stdout
from datetime import timedelta

from django.conf import settings
from django.test import override_settings
from django.utils import timezone

from collabdocs.models import AuditLog, Document, Workspace, WorkspaceMember
from collabdocs.test_base import DocumentTagTestBase, make_user


class DocumentSignalTests(DocumentTagTestBase):
    def doc_logs(self, doc):
        return AuditLog.objects.filter(model_name='Document', object_id=str(doc.pk))

    def test_create_via_api_writes_created_log(self):
        self.login(self.editor)
        res = self.client.post(
            '/api/documents/',
            {'title': 'Logged doc', 'content': 'x', 'workspace': str(self.workspace.id), 'status': 'draft'},
            format='json',
        )
        self.assertEqual(res.status_code, 201)
        logs = AuditLog.objects.filter(object_id=res.data['id'])
        self.assertEqual(logs.count(), 1)
        log = logs.get()
        self.assertEqual((log.action, log.model_name, log.actor), ('created', 'Document', self.editor))

    def test_update_via_api_writes_updated_log_not_created(self):
        doc = self.make_doc()
        self.login(self.editor)
        self.client.patch(f'/api/documents/{doc.id}/', {'content': 'edited'}, format='json')
        self.assertEqual(
            list(self.doc_logs(doc).order_by('timestamp').values_list('action', flat=True)),
            ['created', 'updated'],
        )

    def test_update_is_attributed_to_the_person_who_saved(self):
        doc = self.make_doc()               # created_by = admin
        self.login(self.editor)
        self.client.patch(f'/api/documents/{doc.id}/', {'content': 'edited'}, format='json')
        self.assertEqual(self.doc_logs(doc).get(action='updated').actor, self.editor)

    def test_plain_orm_save_is_logged_too_and_falls_back_to_created_by(self):
        doc = self.make_doc()
        doc.content = 'changed in a shell'
        doc.save()
        log = self.doc_logs(doc).get(action='updated')
        self.assertEqual(log.actor, self.admin)

    def test_each_save_gives_one_log_and_one_version(self):
        doc = self.make_doc()
        for text in ('b', 'c'):
            doc.content = text
            doc.save()
        self.assertEqual(self.doc_logs(doc).count(), 3)
        self.assertEqual(doc.versions.count(), 3)

    def test_log_is_rolled_back_together_with_the_document(self):
        before = AuditLog.objects.count()
        with override_settings(DEBUG=True):
            self.login(self.editor)
            res = self.client.post(
                '/api/documents/',
                {'title': 'Ghost doc', 'content': 'x', 'workspace': str(self.workspace.id), 'status': 'draft'},
                format='json',
                HTTP_X_SIMULATE_FAILURE='version',
            )
        self.assertEqual(res.status_code, 500)
        self.assertEqual(AuditLog.objects.count(), before)
        self.assertFalse(Document.objects.filter(title='Ghost doc').exists())

    def test_failed_update_leaves_no_new_log(self):
        doc = self.make_doc()
        before = self.doc_logs(doc).count()
        with override_settings(DEBUG=True):
            self.login(self.editor)
            res = self.client.patch(
                f'/api/documents/{doc.id}/', {'content': 'nope'}, format='json',
                HTTP_X_SIMULATE_FAILURE='version',
            )
        self.assertEqual(res.status_code, 500)
        self.assertEqual(self.doc_logs(doc).count(), before)

    def test_signal_is_connected_from_app_ready(self):
        from django.db.models.signals import post_save
        names = [r[1]().__name__ for r in post_save.receivers if r[1]() is not None]
        self.assertIn('write_document_audit_log', names)


class AuditLogApiTests(DocumentTagTestBase):
    def setUp(self):
        super().setUp()
        self.doc = self.make_doc('Audited doc')       # admin created -> 'created' by admin
        self.doc.content = 'edit by editor'
        self.doc._saved_by = self.editor
        self.doc.save()                                # 'updated' by editor

        self.other_ws = Workspace.objects.create(name='Other', owner=self.outsider)
        WorkspaceMember.objects.create(workspace=self.other_ws, user=self.outsider, role='admin')
        self.secret = Document.objects.create(
            title='Secret', content='x', workspace=self.other_ws,
            created_by=self.outsider, status='draft',
        )

    def get_logs(self, user, query=''):
        self.login(user)
        res = self.client.get('/api/audit-logs/' + query)
        self.assertEqual(res.status_code, 200, res.data)
        return res.data

    def test_workspace_admin_sees_all_logs_for_their_documents(self):
        logs = self.get_logs(self.admin)
        self.assertEqual({(l['action'], l['object_id']) for l in logs},
                         {('created', str(self.doc.id)), ('updated', str(self.doc.id))})
        self.assertNotIn(str(self.secret.id), {l['object_id'] for l in logs})

    def test_editor_sees_only_their_own_actions(self):
        logs = self.get_logs(self.editor)
        self.assertEqual([(l['action'], l['actor_username']) for l in logs], [('updated', 'editor')])

    def test_viewer_without_actions_sees_nothing(self):
        self.assertEqual(self.get_logs(self.viewer), [])

    def test_other_workspace_admin_cannot_see_these_logs(self):
        logs = self.get_logs(self.outsider)
        self.assertEqual({l['object_id'] for l in logs}, {str(self.secret.id)})

    def test_staff_sees_everything(self):
        staff = make_user('staffer', is_staff=True)
        self.assertEqual(len(self.get_logs(staff)), AuditLog.objects.count())

    def test_detail_visible_and_hidden(self):
        mine = AuditLog.objects.filter(object_id=str(self.doc.id)).first()
        self.login(self.admin)
        self.assertEqual(self.client.get(f'/api/audit-logs/{mine.id}/').status_code, 200)
        self.login(self.viewer)
        self.assertEqual(self.client.get(f'/api/audit-logs/{mine.id}/').status_code, 404)
        self.assertEqual(self.client.get('/api/audit-logs/11111111-1111-1111-1111-111111111111/').status_code, 404)

    def test_filters(self):
        self.assertEqual({l['action'] for l in self.get_logs(self.admin, '?action=updated')}, {'updated'})
        self.assertEqual(len(self.get_logs(self.admin, '?action_in=created,updated')), 2)
        self.assertEqual(len(self.get_logs(self.admin, '?model_name=document')), 2)
        self.assertEqual(len(self.get_logs(self.admin, f'?object_id={self.doc.id}')), 2)
        self.assertEqual(len(self.get_logs(self.admin, f'?actor={self.editor.id}')), 1)
        future = (timezone.now() + timedelta(days=1)).strftime('%Y-%m-%dT%H:%M:%SZ')
        self.assertEqual(self.get_logs(self.admin, f'?timestamp_after={future}'), [])
        self.assertEqual(len(self.get_logs(self.admin, f'?timestamp_before={future}')), 2)

    def test_newest_first(self):
        logs = self.get_logs(self.admin)
        self.assertEqual([l['action'] for l in logs], ['updated', 'created'])

    def test_read_only(self):
        self.login(self.admin)
        self.assertEqual(self.client.post('/api/audit-logs/', {'action': 'x'}, format='json').status_code, 405)
        log = AuditLog.objects.first()
        self.assertEqual(self.client.delete(f'/api/audit-logs/{log.id}/').status_code, 405)
        self.assertEqual(self.client.put(f'/api/audit-logs/{log.id}/', {}, format='json').status_code, 405)

    def test_authentication_required(self):
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get('/api/audit-logs/').status_code, 401)


@override_settings(REQUEST_LOGGING_ENABLED=True)
class RequestLoggingMiddlewareTests(DocumentTagTestBase):
    def capture(self, method, url, **kwargs):
        self.login(self.admin)
        out = io.StringIO()
        with redirect_stdout(out):
            res = getattr(self.client, method)(url, **kwargs)
        return res, out.getvalue()

    def test_is_registered_in_settings(self):
        self.assertIn('collabdocs.middleware.RequestLoggingMiddleware', settings.MIDDLEWARE)

    def test_logs_method_path_status_and_milliseconds(self):
        res, output = self.capture('get', '/api/documents/')
        self.assertEqual(res.status_code, 200)
        self.assertRegex(output, r'GET /api/documents/ -> 200 \(\d+\.\d{2} ms\)')

    def test_logs_post_put_patch_delete(self):
        doc = self.make_doc()
        body = {'title': 'Logged title', 'content': 'x', 'workspace': str(self.workspace.id), 'status': 'draft'}
        _, out = self.capture('post', '/api/documents/', data=body, format='json')
        self.assertIn('POST /api/documents/ -> 201', out)
        _, out = self.capture('put', f'/api/documents/{doc.id}/', data=body, format='json')
        self.assertIn(f'PUT /api/documents/{doc.id}/ -> 200', out)
        _, out = self.capture('patch', f'/api/documents/{doc.id}/', data={'content': 'y'}, format='json')
        self.assertIn(f'PATCH /api/documents/{doc.id}/ -> 200', out)
        _, out = self.capture('delete', f'/api/documents/{doc.id}/')
        self.assertIn(f'DELETE /api/documents/{doc.id}/ -> 204', out)

    def test_logs_error_statuses(self):
        _, out = self.capture('get', '/api/documents/11111111-1111-1111-1111-111111111111/')
        self.assertIn('-> 404', out)
        self.client.force_authenticate(user=None)
        out = io.StringIO()
        with redirect_stdout(out):
            self.client.get('/api/documents/')
        self.assertIn('-> 401', out.getvalue())

    def test_path_excludes_query_string(self):
        _, out = self.capture('get', '/api/documents/?status=draft')
        self.assertIn('GET /api/documents/ ->', out)
        self.assertNotIn('status=draft', out)

    @override_settings(REQUEST_LOGGING_ENABLED=False)
    def test_can_be_switched_off(self):
        _, out = self.capture('get', '/api/documents/')
        self.assertEqual(out, '')