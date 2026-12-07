from datetime import timedelta

from django.utils import timezone

from collabdocs.models import Comment, Workspace, WorkspaceMember
from collabdocs.test_base import DocumentTagTestBase


class CommentTestBase(DocumentTagTestBase):
    def setUp(self):
        super().setUp()
        self.doc = self.make_doc('Commented doc')

    def post_comment(self, user, content='Nice work', parent=None, document=None):
        self.login(user)
        body = {'document': str((document or self.doc).id), 'content': content}
        if parent is not None:
            body['parent'] = str(parent.id)
        return self.client.post('/api/comments/', body, format='json')

    def make_comment(self, author, content='hello', parent=None, document=None):
        return Comment.objects.create(
            document=document or self.doc, author=author, content=content, parent=parent
        )


class CommentCreateTests(CommentTestBase):
    def test_top_level_comment(self):
        res = self.post_comment(self.editor)
        self.assertEqual(res.status_code, 201, res.data)
        self.assertIsNone(res.data['parent'])
        self.assertEqual(res.data['author'], self.editor.id)
        self.assertEqual(res.data['author_username'], 'editor')
        self.assertEqual(res.data['reply_count'], 0)

    def test_reply_sets_parent_and_updates_reply_count(self):
        top = Comment.objects.get(id=self.post_comment(self.editor).data['id'])
        reply = self.post_comment(self.viewer, 'I agree', parent=top)
        self.assertEqual(reply.status_code, 201, reply.data)
        self.assertEqual(str(reply.data['parent']), str(top.id))
        self.assertEqual([str(i) for i in top.replies.values_list('id', flat=True)], [reply.data['id']])
        detail = self.client.get(f'/api/comments/{top.id}/')
        self.assertEqual(detail.data['reply_count'], 1)

    def test_replying_to_a_reply_is_allowed(self):
        top = self.make_comment(self.admin)
        reply = self.make_comment(self.editor, parent=top)
        res = self.post_comment(self.viewer, 'deeper', parent=reply)
        self.assertEqual(res.status_code, 201, res.data)

    def test_every_member_role_can_comment(self):
        for user in (self.admin, self.editor, self.viewer):
            self.assertEqual(self.post_comment(user).status_code, 201)

    def test_outsider_cannot_comment(self):
        res = self.post_comment(self.outsider)
        self.assertEqual(res.status_code, 403)
        self.assertEqual(Comment.objects.count(), 0)

    def test_validation_errors(self):
        self.assertEqual(self.post_comment(self.editor, '   ').status_code, 400)
        self.assertEqual(self.post_comment(self.editor, 'x' * 5001).status_code, 400)
        self.login(self.editor)
        self.assertEqual(self.client.post('/api/comments/', {'content': 'no doc'}, format='json').status_code, 400)
        res = self.client.post(
            '/api/comments/',
            {'document': '11111111-1111-1111-1111-111111111111', 'content': 'ghost'},
            format='json',
        )
        self.assertEqual(res.status_code, 400)

    def test_parent_must_belong_to_same_document(self):
        other_doc = self.make_doc('Other doc')
        foreign = self.make_comment(self.admin, document=other_doc)
        res = self.post_comment(self.editor, 'wrong thread', parent=foreign)
        self.assertEqual(res.status_code, 400)
        self.assertIn('parent', res.data)

    def test_inactive_workspace_blocks_comments(self):
        Workspace.objects.filter(id=self.workspace.id).update(is_active=False)
        res = self.post_comment(self.editor)
        self.assertEqual(res.status_code, 400)
        self.assertIn('document', res.data)

    def test_authentication_required(self):
        self.assertEqual(self.client.get('/api/comments/').status_code, 401)
        self.assertEqual(self.client.post('/api/comments/', {}, format='json').status_code, 401)


class CommentReadTests(CommentTestBase):
    def setUp(self):
        super().setUp()
        self.top = self.make_comment(self.admin, 'Top level question')
        self.reply = self.make_comment(self.editor, 'Reply about python', parent=self.top)
        self.other = self.make_comment(self.viewer, 'Separate remark')
        Comment.objects.filter(id=self.other.id).update(created_at=timezone.now() - timedelta(days=10))

    def ids(self, query=''):
        self.login(self.viewer)
        res = self.client.get('/api/comments/' + query)
        self.assertEqual(res.status_code, 200, res.data)
        return {str(c['id']) for c in res.data}

    def test_list_and_detail(self):
        self.assertEqual(self.ids(), {str(self.top.id), str(self.reply.id), str(self.other.id)})
        res = self.client.get(f'/api/comments/{str(self.top.id)}/')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data['reply_count'], 1)

    def test_filters(self):
        self.assertEqual(self.ids(f'?document={str(self.doc.id)}'), {str(self.top.id), str(self.reply.id), str(self.other.id)})
        self.assertEqual(self.ids('?top_level=true'), {str(self.top.id), str(self.other.id)})
        self.assertEqual(self.ids('?top_level=false'), {str(self.reply.id)})
        self.assertEqual(self.ids(f'?parent={str(self.top.id)}'), {str(self.reply.id)})
        self.assertEqual(self.ids(f'?author={str(self.viewer.id)}'), {str(self.other.id)})
        self.assertEqual(self.ids('?content=PYTHON'), {str(self.reply.id)})
        self.assertEqual(self.ids('?min_replies=1'), {str(self.top.id)})
        cutoff = (timezone.now() - timedelta(days=3)).strftime('%Y-%m-%dT%H:%M:%SZ')
        self.assertEqual(self.ids(f'?created_after={cutoff}'), {str(self.top.id), str(self.reply.id)})
        self.assertEqual(self.ids(f'?created_before={cutoff}'), {str(self.other.id)})
        self.assertEqual(self.ids(f'?document_in={str(self.doc.id)}'), {str(self.top.id), str(self.reply.id), str(self.other.id)})

    def test_bad_filter_value_is_400(self):
        self.login(self.viewer)
        self.assertEqual(self.client.get('/api/comments/?document=nope').status_code, 400)

    def test_replies_action(self):
        self.login(self.viewer)
        res = self.client.get(f'/api/comments/{str(self.top.id)}/replies/')
        self.assertEqual(res.status_code, 200)
        self.assertEqual([str(c['id']) for c in res.data], [str(self.reply.id)])

    def test_outsider_sees_nothing(self):
        self.login(self.outsider)
        self.assertEqual(self.client.get('/api/comments/').data, [])
        self.assertEqual(self.client.get(f'/api/comments/{str(self.top.id)}/').status_code, 404)
        self.assertEqual(self.client.get(f'/api/comments/{str(self.top.id)}/replies/').status_code, 404)

    def test_unknown_comment_is_404(self):
        self.login(self.viewer)
        self.assertEqual(self.client.get('/api/comments/11111111-1111-1111-1111-111111111111/').status_code, 404)

    def test_list_uses_one_query(self):
        self.login(self.viewer)
        with self.assertNumQueries(1):
            self.client.get('/api/comments/')


class CommentEditDeleteTests(CommentTestBase):
    def setUp(self):
        super().setUp()
        self.mine = self.make_comment(self.editor, 'my words')
        self.theirs = self.make_comment(self.viewer, 'their words')

    def test_author_can_edit_with_patch_and_put(self):
        self.login(self.editor)
        res = self.client.patch(f'/api/comments/{self.mine.id}/', {'content': 'edited'}, format='json')
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data['content'], 'edited')
        res = self.client.put(
            f'/api/comments/{self.mine.id}/',
            {'document': str(self.doc.id), 'content': 'edited again'},
            format='json',
        )
        self.assertEqual(res.status_code, 200, res.data)

    def test_only_author_can_edit_even_admin(self):
        for user in (self.admin, self.editor):
            self.login(user)
            res = self.client.patch(f'/api/comments/{self.theirs.id}/', {'content': 'hijack'}, format='json')
            self.assertEqual(res.status_code, 403)
        self.theirs.refresh_from_db()
        self.assertEqual(self.theirs.content, 'their words')

    def test_cannot_change_document_or_parent(self):
        other_doc = self.make_doc('Other doc')
        self.login(self.editor)
        res = self.client.patch(f'/api/comments/{self.mine.id}/', {'document': str(other_doc.id)}, format='json')
        self.assertEqual(res.status_code, 400)
        res = self.client.patch(f'/api/comments/{self.mine.id}/', {'parent': str(self.theirs.id)}, format='json')
        self.assertEqual(res.status_code, 400)

    def test_author_can_delete_own(self):
        self.login(self.editor)
        self.assertEqual(self.client.delete(f'/api/comments/{self.mine.id}/').status_code, 204)

    def test_admin_can_delete_any_comment(self):
        self.login(self.admin)
        self.assertEqual(self.client.delete(f'/api/comments/{self.theirs.id}/').status_code, 204)

    def test_editor_and_viewer_cannot_delete_others(self):
        for user, target in ((self.editor, self.theirs), (self.viewer, self.mine)):
            self.login(user)
            self.assertEqual(self.client.delete(f'/api/comments/{target.id}/').status_code, 403)
        self.assertEqual(Comment.objects.count(), 2)

    def test_deleting_a_comment_deletes_its_whole_thread(self):
        reply = self.make_comment(self.viewer, 'reply', parent=self.mine)
        self.make_comment(self.admin, 'reply to reply', parent=reply)
        self.login(self.editor)
        self.assertEqual(self.client.delete(f'/api/comments/{self.mine.id}/').status_code, 204)
        self.assertEqual(list(Comment.objects.values_list('content', flat=True)), ['their words'])

    def test_deleting_a_reply_keeps_the_parent(self):
        reply = self.make_comment(self.viewer, 'reply', parent=self.mine)
        self.login(self.viewer)
        self.assertEqual(self.client.delete(f'/api/comments/{reply.id}/').status_code, 204)
        self.assertTrue(Comment.objects.filter(id=self.mine.id).exists())