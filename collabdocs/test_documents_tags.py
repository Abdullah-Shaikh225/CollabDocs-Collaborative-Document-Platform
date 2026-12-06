from datetime import timedelta

from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from collabdocs.models import (
    Document,
    DocumentVersion,
    Tag,
    User,
    Workspace,
    WorkspaceMember,
)


def make_user(name):
    return User.objects.create_user(
        username=name,
        password='Str0ng-pass!',
        email=f'{name}@example.com',
        phone=str(abs(hash(name)))[:10],
        first_name=name,
        last_name='Tester',
    )


class DocumentTagTestBase(TestCase):
    def setUp(self):
        self.admin = make_user('admin')
        self.editor = make_user('editor')
        self.viewer = make_user('viewer')
        self.outsider = make_user('outsider')

        self.workspace = Workspace.objects.create(name='Team', owner=self.admin)
        for user, role in (
            (self.admin, WorkspaceMember.Role.ADMIN),
            (self.editor, WorkspaceMember.Role.EDITOR),
            (self.viewer, WorkspaceMember.Role.VIEWER),
        ):
            WorkspaceMember.objects.create(workspace=self.workspace, user=user, role=role)

        self.client = APIClient()

    def login(self, user):
        self.client.force_authenticate(user=user)

    def make_doc(self, title='Design notes', content='Some text', status='draft', ws=None):
        return Document.objects.create(
            title=title,
            content=content,
            workspace=ws or self.workspace,
            created_by=self.admin,
            status=status,
        )


class DocumentCrudTests(DocumentTagTestBase):
    def test_create_document_creates_version_one(self):
        self.login(self.editor)
        res = self.client.post(
            '/api/documents/',
            {'title': 'Spec', 'content': 'v1', 'workspace': str(self.workspace.id), 'status': 'draft'},
            format='json',
        )
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data['latest_version_number'], 1)
        doc = Document.objects.get(id=res.data['id'])
        self.assertEqual(doc.versions.count(), 1)
        self.assertEqual(doc.created_by, self.editor)

    def test_update_creates_new_version(self):
        doc = self.make_doc()
        self.login(self.editor)
        res = self.client.put(
            f'/api/documents/{doc.id}/',
            {'title': 'Design notes', 'content': 'changed', 'workspace': str(self.workspace.id), 'status': 'published'},
            format='json',
        )
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data['latest_version_number'], 2)
        self.assertEqual(
            list(doc.versions.order_by('version_number').values_list('version_number', flat=True)),
            [1, 2],
        )

    def test_patch_creates_new_version(self):
        doc = self.make_doc()
        self.login(self.admin)
        res = self.client.patch(f'/api/documents/{doc.id}/', {'content': 'patched'}, format='json')
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(doc.versions.count(), 2)

    def test_retrieve_document(self):
        doc = self.make_doc()
        self.login(self.viewer)
        res = self.client.get(f'/api/documents/{doc.id}/')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data['title'], 'Design notes')

    def test_viewer_cannot_create_or_update_or_delete(self):
        doc = self.make_doc()
        self.login(self.viewer)
        body = {'title': 'Nope nope', 'content': 'x', 'workspace': str(self.workspace.id), 'status': 'draft'}
        self.assertEqual(self.client.post('/api/documents/', body, format='json').status_code, 403)
        self.assertEqual(self.client.put(f'/api/documents/{doc.id}/', body, format='json').status_code, 403)
        self.assertEqual(self.client.delete(f'/api/documents/{doc.id}/').status_code, 403)

    def test_outsider_cannot_see_or_create(self):
        doc = self.make_doc()
        self.login(self.outsider)
        self.assertEqual(self.client.get(f'/api/documents/{doc.id}/').status_code, 404)
        self.assertEqual(self.client.get('/api/documents/').data, [])
        body = {'title': 'Sneaky', 'content': 'x', 'workspace': str(self.workspace.id), 'status': 'draft'}
        self.assertEqual(self.client.post('/api/documents/', body, format='json').status_code, 403)

    def test_delete_document(self):
        doc = self.make_doc()
        self.login(self.editor)
        self.assertEqual(self.client.delete(f'/api/documents/{doc.id}/').status_code, 204)
        self.assertFalse(Document.objects.filter(id=doc.id).exists())

    def test_unknown_document_returns_404(self):
        self.login(self.admin)
        res = self.client.get('/api/documents/11111111-1111-1111-1111-111111111111/')
        self.assertEqual(res.status_code, 404)

    def test_validation_errors(self):
        self.login(self.admin)
        base = {'content': 'x', 'workspace': str(self.workspace.id), 'status': 'draft'}
        res = self.client.post('/api/documents/', {**base, 'title': 'ab'}, format='json')
        self.assertEqual(res.status_code, 400)
        self.assertIn('title', res.data)
        res = self.client.post('/api/documents/', {**base, 'title': 'Valid', 'status': 'wrong'}, format='json')
        self.assertEqual(res.status_code, 400)
        self.assertIn('status', res.data)

    def test_inactive_workspace_blocks_create(self):
        Workspace.objects.filter(id=self.workspace.id).update(is_active=False)
        self.login(self.admin)
        res = self.client.post(
            '/api/documents/',
            {'title': 'Valid', 'content': 'x', 'workspace': str(self.workspace.id), 'status': 'draft'},
            format='json',
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn('workspace', res.data)

    def test_cannot_move_document_to_other_workspace(self):
        other = Workspace.objects.create(name='Other', owner=self.admin)
        WorkspaceMember.objects.create(workspace=other, user=self.admin, role='admin')
        doc = self.make_doc()
        self.login(self.admin)
        res = self.client.patch(f'/api/documents/{doc.id}/', {'workspace': str(other.id)}, format='json')
        self.assertEqual(res.status_code, 400)

    @override_settings(DEBUG=True)
    def test_simulated_failure_rolls_back_update_and_version(self):
        doc = self.make_doc(title='Original title')
        self.login(self.editor)
        res = self.client.put(
            f'/api/documents/{doc.id}/',
            {'title': 'Changed title', 'content': 'changed', 'workspace': str(self.workspace.id), 'status': 'draft'},
            format='json',
            HTTP_X_SIMULATE_FAILURE='version',
        )
        self.assertEqual(res.status_code, 500)
        doc.refresh_from_db()
        self.assertEqual(doc.title, 'Original title')
        self.assertEqual(DocumentVersion.objects.filter(document=doc).count(), 1)

    @override_settings(DEBUG=True)
    def test_simulated_failure_rolls_back_create(self):
        self.login(self.editor)
        res = self.client.post(
            '/api/documents/',
            {'title': 'Ghost doc', 'content': 'x', 'workspace': str(self.workspace.id), 'status': 'draft'},
            format='json',
            HTTP_X_SIMULATE_FAILURE='version',
        )
        self.assertEqual(res.status_code, 500)
        self.assertFalse(Document.objects.filter(title='Ghost doc').exists())

    def test_versions_action(self):
        doc = self.make_doc()
        doc.content = 'second'
        doc.save()
        self.login(self.viewer)
        res = self.client.get(f'/api/documents/{doc.id}/versions/')
        self.assertEqual(res.status_code, 200)
        self.assertEqual([v['version_number'] for v in res.data], [1, 2])

    def test_list_uses_constant_number_of_queries(self):
        for i in range(5):
            doc = self.make_doc(title=f'Doc number {i}')
            doc.tags.add(Tag.objects.create(name=f'tag{i}'))
        self.login(self.admin)
        # 1 query for documents (+ workspace + creator via select_related), 1 for the tags prefetch
        with self.assertNumQueries(2):
            self.client.get('/api/documents/')


class DocumentFilterTests(DocumentTagTestBase):
    def setUp(self):
        super().setUp()
        self.python_doc = self.make_doc('Python guide', 'Learn django basics', 'published')
        self.notes_doc = self.make_doc('Meeting notes', 'We talked about python', 'draft')
        self.old_doc = self.make_doc('Archive thing', 'ancient', 'archived')
        Document.objects.filter(id=self.old_doc.id).update(updated_at=timezone.now() - timedelta(days=30))
        tag = Tag.objects.create(name='backend')
        self.old_doc.tags.add(tag)
        self.login(self.admin)

    def titles(self, query):
        res = self.client.get('/api/documents/' + query)
        self.assertEqual(res.status_code, 200, res.data)
        return {d['title'] for d in res.data}

    def test_status_exact_and_in(self):
        self.assertEqual(self.titles('?status=draft'), {'Meeting notes'})
        self.assertEqual(self.titles('?status_in=draft,published'), {'Python guide', 'Meeting notes'})

    def test_invalid_status_is_400(self):
        self.assertEqual(self.client.get('/api/documents/?status=bogus').status_code, 400)

    def test_title_icontains(self):
        self.assertEqual(self.titles('?title=GUIDE'), {'Python guide'})

    def test_date_gte_lte(self):
        cutoff = (timezone.now() - timedelta(days=7)).strftime('%Y-%m-%dT%H:%M:%SZ')
        self.assertEqual(self.titles(f'?updated_after={cutoff}'), {'Python guide', 'Meeting notes'})
        self.assertEqual(self.titles(f'?updated_before={cutoff}'), {'Archive thing'})

    def test_or_search_title_content_tag(self):
        # "python" matches one title and one content; "backend" matches a tag.
        self.assertEqual(self.titles('?search=python'), {'Python guide', 'Meeting notes'})
        self.assertEqual(self.titles('?search=backend'), {'Archive thing'})
        self.assertEqual(self.titles('?search=guide+ancient'), {'Python guide', 'Archive thing'})

    def test_tag_filter(self):
        self.assertEqual(self.titles('?tag=BACKEND'), {'Archive thing'})
        self.assertEqual(self.titles('?tag_in=backend,nothing'), {'Archive thing'})

    def test_version_range(self):
        self.python_doc.content = 'edited'
        self.python_doc.save()
        self.assertEqual(self.titles('?min_versions=2'), {'Python guide'})
        self.assertEqual(self.titles('?max_versions=1'), {'Meeting notes', 'Archive thing'})

    def test_workspace_filter_and_ordering(self):
        res = self.client.get(f'/api/documents/?workspace={self.workspace.id}&ordering=title')
        self.assertEqual([d['title'] for d in res.data], ['Archive thing', 'Meeting notes', 'Python guide'])
        self.assertEqual(self.client.get('/api/documents/?workspace=not-a-uuid').status_code, 400)


class DocumentTagActionTests(DocumentTagTestBase):
    def setUp(self):
        super().setUp()
        self.doc = self.make_doc()

    def test_attach_creates_and_reuses_tags(self):
        self.login(self.editor)
        res = self.client.post(f'/api/documents/{self.doc.id}/tags/', {'tags': ['Python', ' django ', 'python']}, format='json')
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(sorted(res.data['tags']), ['django', 'python'])
        self.assertEqual(Tag.objects.count(), 2)

    def test_attach_validation(self):
        self.login(self.editor)
        for bad in ({'tags': []}, {'tags': ['a']}, {'tags': ['bad$name']}, {}):
            res = self.client.post(f'/api/documents/{self.doc.id}/tags/', bad, format='json')
            self.assertEqual(res.status_code, 400, bad)

    def test_viewer_cannot_attach_but_can_list(self):
        self.doc.tags.add(Tag.objects.create(name='python'))
        self.login(self.viewer)
        res = self.client.post(f'/api/documents/{self.doc.id}/tags/', {'tags': ['x1']}, format='json')
        self.assertEqual(res.status_code, 403)
        res = self.client.get(f'/api/documents/{self.doc.id}/tags/')
        self.assertEqual(res.data, ['python'])

    def test_detach(self):
        self.doc.tags.add(Tag.objects.create(name='python'), Tag.objects.create(name='django'))
        self.login(self.editor)
        res = self.client.delete(f'/api/documents/{self.doc.id}/tags/', {'tags': ['python']}, format='json')
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data['tags'], ['django'])
        self.assertTrue(Tag.objects.filter(name='python').exists())

    def test_detach_unattached_tag_is_404(self):
        self.login(self.editor)
        res = self.client.delete(f'/api/documents/{self.doc.id}/tags/', {'tags': ['ghost']}, format='json')
        self.assertEqual(res.status_code, 404)

    def test_stats_and_summary(self):
        self.doc.tags.add(Tag.objects.create(name='python'))
        self.make_doc('Second one', status='published')
        self.login(self.admin)
        stats = self.client.get(f'/api/documents/{self.doc.id}/stats/')
        self.assertEqual(stats.status_code, 200)
        self.assertEqual(stats.data['version_count'], 1)
        self.assertEqual(stats.data['tag_count'], 1)
        summary = self.client.get('/api/documents/summary/')
        self.assertEqual(summary.status_code, 200)
        self.assertEqual(summary.data['total_documents'], 2)
        self.assertEqual(summary.data['by_status'], {'draft': 1, 'published': 1, 'archived': 0})
        self.assertEqual(summary.data['by_workspace'][0]['document_count'], 2)


class TagCrudTests(DocumentTagTestBase):
    def test_create_normalizes_and_returns_201(self):
        self.login(self.viewer)
        res = self.client.post('/api/tags/', {'name': '  Machine   Learning '}, format='json')
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data['name'], 'machine learning')
        self.assertEqual(res.data['document_count'], 0)

    def test_duplicate_tag_is_409(self):
        Tag.objects.create(name='python')
        self.login(self.admin)
        res = self.client.post('/api/tags/', {'name': 'PYTHON'}, format='json')
        self.assertEqual(res.status_code, 409)
        self.assertIn('detail', res.data)

    def test_invalid_tag_is_400(self):
        self.login(self.admin)
        self.assertEqual(self.client.post('/api/tags/', {'name': 'x'}, format='json').status_code, 400)
        self.assertEqual(self.client.post('/api/tags/', {'name': '!!'}, format='json').status_code, 400)
        self.assertEqual(self.client.post('/api/tags/', {}, format='json').status_code, 400)

    def test_list_detail_filters_and_counts(self):
        python = Tag.objects.create(name='python')
        Tag.objects.create(name='unused')
        hidden_ws = Workspace.objects.create(name='Hidden', owner=self.outsider)
        WorkspaceMember.objects.create(workspace=hidden_ws, user=self.outsider, role='admin')
        python.documents.add(self.make_doc('One doc'), self.make_doc('Two doc'))
        python.documents.add(self.make_doc('Secret doc', ws=hidden_ws))
        self.login(self.admin)

        res = self.client.get('/api/tags/')
        counts = {t['name']: t['document_count'] for t in res.data}
        self.assertEqual(counts, {'python': 2, 'unused': 0})  # secret doc not counted

        self.assertEqual([t['name'] for t in self.client.get('/api/tags/?name=pyth').data], ['python'])
        self.assertEqual([t['name'] for t in self.client.get('/api/tags/?min_documents=1').data], ['python'])
        self.assertEqual(self.client.get(f'/api/tags/{python.id}/').data['document_count'], 2)
        popular = self.client.get('/api/tags/popular/?limit=1')
        self.assertEqual([t['name'] for t in popular.data], ['python'])

    def test_rename_and_delete(self):
        tag = Tag.objects.create(name='old')
        Tag.objects.create(name='taken')
        self.login(self.editor)
        self.assertEqual(self.client.patch(f'/api/tags/{tag.id}/', {'name': 'New'}, format='json').data['name'], 'new')
        self.assertEqual(self.client.put(f'/api/tags/{tag.id}/', {'name': 'taken'}, format='json').status_code, 409)
        self.assertEqual(self.client.delete(f'/api/tags/{tag.id}/').status_code, 204)

    def test_viewer_cannot_change_tag_used_in_workspace(self):
        tag = Tag.objects.create(name='shared')
        tag.documents.add(self.make_doc())
        self.login(self.viewer)
        self.assertEqual(self.client.patch(f'/api/tags/{tag.id}/', {'name': 'renamed'}, format='json').status_code, 403)
        self.assertEqual(self.client.delete(f'/api/tags/{tag.id}/').status_code, 403)

    def test_unknown_tag_is_404(self):
        self.login(self.admin)
        self.assertEqual(self.client.get('/api/tags/11111111-1111-1111-1111-111111111111/').status_code, 404)

    def test_authentication_required(self):
        self.assertEqual(self.client.get('/api/tags/').status_code, 401)
        self.assertEqual(self.client.get('/api/documents/').status_code, 401)


class VersionAuthorTests(DocumentTagTestBase):
    def test_update_records_who_saved_the_version(self):
        doc = self.make_doc()
        self.login(self.editor)
        self.client.patch(f'/api/documents/{doc.id}/', {'content': 'edited'}, format='json')
        latest = doc.versions.order_by('-version_number').first()
        self.assertEqual(latest.version_number, 2)
        self.assertEqual(latest.saved_by, self.editor)