"""Regression tests for the existing auth, user, workspace and RBAC behaviour."""
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from collabdocs.models import User, Workspace, WorkspaceMember
from collabdocs.test_base import DocumentTagTestBase, make_user

FAST_HASHER = ['django.contrib.auth.hashers.MD5PasswordHasher']
GOOD_PASSWORD = 'Str0ng-Pass#2026'


def user_payload(n=1, **overrides):
    data = {
        'username': f'user{n}',
        'first_name': 'Test',
        'last_name': f'User{n}',
        'email': f'user{n}@example.com',
        'phone': f'90000000{n:02d}',
        'password': GOOD_PASSWORD,
    }
    data.update(overrides)
    return data


@override_settings(PASSWORD_HASHERS=FAST_HASHER)
class RegistrationAndTokenTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def test_register_without_login(self):
        res = self.client.post('/api/users/', user_payload(), format='json')
        self.assertEqual(res.status_code, 201, res.data)
        self.assertNotIn('password', res.data)
        user = User.objects.get(username='user1')
        self.assertTrue(user.check_password(GOOD_PASSWORD))

    def test_register_rejects_bad_input(self):
        self.client.post('/api/users/', user_payload(), format='json')
        cases = {
            'duplicate username': user_payload(2, username='user1'),
            'duplicate email': user_payload(3, email='user1@example.com'),
            'duplicate phone': user_payload(4, phone='9000000001'),
            'weak password': user_payload(5, password='123'),
            'common password': user_payload(6, password='password'),
            'missing email': {k: v for k, v in user_payload(7).items() if k != 'email'},
        }
        for label, body in cases.items():
            res = self.client.post('/api/users/', body, format='json')
            self.assertEqual(res.status_code, 400, f'{label}: {res.data}')

    def test_token_login(self):
        self.client.post('/api/users/', user_payload(), format='json')
        res = self.client.post('/api/token/', {'username': 'user1', 'password': GOOD_PASSWORD}, format='json')
        self.assertEqual(res.status_code, 200)
        self.assertIn('token', res.data)

    def test_token_login_wrong_password(self):
        self.client.post('/api/users/', user_payload(), format='json')
        res = self.client.post('/api/token/', {'username': 'user1', 'password': 'wrong'}, format='json')
        self.assertEqual(res.status_code, 400)

    def test_token_authenticates_requests(self):
        self.client.post('/api/users/', user_payload(), format='json')
        token = self.client.post('/api/token/', {'username': 'user1', 'password': GOOD_PASSWORD}, format='json').data['token']
        self.assertEqual(self.client.get('/api/documents/').status_code, 401)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token}')
        self.assertEqual(self.client.get('/api/documents/').status_code, 200)
        self.client.credentials(HTTP_AUTHORIZATION='Token not-a-real-token')
        self.assertEqual(self.client.get('/api/documents/').status_code, 401)

    def test_user_detail_requires_login(self):
        user = make_user('someone')
        self.assertEqual(self.client.get(f'/api/users/{user.id}/').status_code, 401)
        self.client.force_authenticate(user=user)
        res = self.client.get(f'/api/users/{user.id}/')
        self.assertEqual(res.status_code, 200)
        self.assertNotIn('password', res.data)
        self.assertEqual(
            self.client.get('/api/users/11111111-1111-1111-1111-111111111111/').status_code, 404
        )


class WorkspaceTests(TestCase):
    def setUp(self):
        self.owner = make_user('owner')
        self.client = APIClient()
        self.client.force_authenticate(user=self.owner)

    def test_create_workspace_makes_owner_an_admin(self):
        res = self.client.post('/api/workspaces/', {'name': 'Team Alpha'}, format='json')
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data['member_count'], 1)
        workspace = Workspace.objects.get(id=res.data['id'])
        self.assertEqual(workspace.owner, self.owner)
        self.assertTrue(workspace.is_active)
        member = WorkspaceMember.objects.get(workspace=workspace, user=self.owner)
        self.assertEqual(member.role, 'admin')

    def test_create_workspace_validation_and_auth(self):
        self.assertEqual(self.client.post('/api/workspaces/', {}, format='json').status_code, 400)
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.post('/api/workspaces/', {'name': 'X'}, format='json').status_code, 401)

    def test_workspace_detail_members_only(self):
        workspace = self.client.post('/api/workspaces/', {'name': 'Private'}, format='json').data
        self.assertEqual(self.client.get(f'/api/workspaces/{workspace["id"]}/').status_code, 200)
        self.client.force_authenticate(user=make_user('stranger'))
        self.assertEqual(self.client.get(f'/api/workspaces/{workspace["id"]}/').status_code, 404)

    def test_workspace_summary(self):
        workspace = self.client.post('/api/workspaces/', {'name': 'Stats'}, format='json').data
        res = self.client.get(f'/api/workspaces/{workspace["id"]}/summary/')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data, {'document_count': 0, 'member_count': 1, 'total_comment_count': 0})


class MembershipAndRbacTests(DocumentTagTestBase):
    def members_url(self, workspace=None):
        return f'/api/workspaces/{(workspace or self.workspace).id}/members/'

    def test_admin_adds_member(self):
        newcomer = make_user('newcomer')
        self.login(self.admin)
        res = self.client.post(self.members_url(), {'user': str(newcomer.id), 'role': 'editor'}, format='json')
        self.assertEqual(res.status_code, 201, res.data)
        self.assertTrue(WorkspaceMember.objects.filter(user=newcomer, role='editor').exists())

    def test_duplicate_member_is_409(self):
        self.login(self.admin)
        res = self.client.post(self.members_url(), {'user': str(self.editor.id), 'role': 'viewer'}, format='json')
        self.assertEqual(res.status_code, 409)
        self.assertIn('already a member', res.data['detail'])
        self.assertEqual(WorkspaceMember.objects.filter(workspace=self.workspace, user=self.editor).count(), 1)

    def test_add_member_validation(self):
        self.login(self.admin)
        newcomer = make_user('newcomer')
        self.assertEqual(self.client.post(self.members_url(), {'user': str(newcomer.id), 'role': 'boss'}, format='json').status_code, 400)
        self.assertEqual(self.client.post(self.members_url(), {'user': '11111111-1111-1111-1111-111111111111', 'role': 'viewer'}, format='json').status_code, 400)
        self.assertEqual(self.client.post(self.members_url(), {'role': 'viewer'}, format='json').status_code, 400)

    def test_only_admins_can_add_members(self):
        newcomer = make_user('newcomer')
        body = {'user': str(newcomer.id), 'role': 'viewer'}
        for user in (self.editor, self.viewer):
            self.login(user)
            self.assertEqual(self.client.post(self.members_url(), body, format='json').status_code, 403)
        self.login(self.outsider)
        self.assertEqual(self.client.post(self.members_url(), body, format='json').status_code, 404)
        self.assertFalse(WorkspaceMember.objects.filter(user=newcomer).exists())

    def test_every_member_can_list_members_outsider_cannot(self):
        for user in (self.admin, self.editor, self.viewer):
            self.login(user)
            res = self.client.get(self.members_url())
            self.assertEqual(res.status_code, 200)
            self.assertEqual(len(res.data), 3)
        self.login(self.outsider)
        self.assertEqual(self.client.get(self.members_url()).status_code, 404)

    def test_role_matrix_on_documents(self):
        """Admin and editor can write documents, viewer can only read, outsider sees nothing."""
        doc = self.make_doc()
        body = {'title': 'Matrix doc', 'content': 'x', 'workspace': str(self.workspace.id), 'status': 'draft'}
        expected = {
            'admin': (201, 200, 200),
            'editor': (201, 200, 200),
            'viewer': (403, 200, 403),
            'outsider': (403, 404, 404),
        }
        for name, (create, read, update) in expected.items():
            self.login(getattr(self, name))
            self.assertEqual(self.client.post('/api/documents/', body, format='json').status_code, create, name)
            self.assertEqual(self.client.get(f'/api/documents/{doc.id}/').status_code, read, name)
            self.assertEqual(self.client.patch(f'/api/documents/{doc.id}/', {'content': 'y'}, format='json').status_code, update, name)