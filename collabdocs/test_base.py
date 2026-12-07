"""Shared set-up for the CollabDocs test modules (not a test module itself)."""
from django.test import TestCase
from rest_framework.test import APIClient

from collabdocs.models import Document, User, Workspace, WorkspaceMember


def make_user(name, **extra):
    # Plain create() skips password hashing, which keeps the suite fast.
    # Tests authenticate with force_authenticate, not passwords.
    return User.objects.create(
        username=name,
        email=f'{name}@example.com',
        phone=str(abs(hash(name)))[:10],
        first_name=name,
        last_name='Tester',
        **extra,
    )


class DocumentTagTestBase(TestCase):
    """One workspace with an admin, an editor and a viewer, plus an outsider."""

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