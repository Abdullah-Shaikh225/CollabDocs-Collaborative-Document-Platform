from rest_framework import serializers

from collabdocs.models import Comment, Document, DocumentVersion, Tag, Workspace


class DocumentSerializer(serializers.ModelSerializer):
    workspace = serializers.PrimaryKeyRelatedField(
        queryset=Workspace.objects.all(),
    )
    created_by = serializers.PrimaryKeyRelatedField(read_only=True)
    tags = serializers.SlugRelatedField(
        many=True,
        read_only=True,
        slug_field='name',
    )
    tag_count = serializers.SerializerMethodField()
    is_published = serializers.SerializerMethodField()
    comment_count = serializers.SerializerMethodField()

    def get_tag_count(self, obj):
        return obj.tags.count()

    def get_is_published(self, obj):
        return obj.status == Document.Status.PUBLISHED

    def get_comment_count(self, obj):
        return getattr(obj, 'comment_count', obj.comments.count())

    class Meta:
        model = Document
        fields = (
            'id',
            'title',
            'content',
            'workspace',
            'created_by',
            'status',
            'updated_at',
            'tags',
            'tag_count',
            'is_published',
            'comment_count',
        )
        read_only_fields = ('id', 'created_by', 'updated_at', 'tags')


class DocumentVersionSerializer(serializers.ModelSerializer):
    class Meta:
        model = DocumentVersion
        fields = ('id', 'version_number', 'content', 'saved_by', 'saved_at')
        read_only_fields = ('id', 'saved_by', 'saved_at')


class DocumentTagsInputSerializer(serializers.Serializer):
    tags = serializers.ListField(
        child=serializers.CharField(max_length=100, allow_blank=False),
        allow_empty=False,
    )

    def validate_tags(self, tags):
        normalized = [name.strip().casefold() for name in tags]
        if any(not name for name in normalized):
            raise serializers.ValidationError('Tag names cannot be blank.')
        if any(len(name) > 100 for name in normalized):
            raise serializers.ValidationError(
                'Tag names cannot exceed 100 characters after normalization.'
            )
        return list(dict.fromkeys(normalized))


class CommentSerializer(serializers.ModelSerializer):
    author_name = serializers.SerializerMethodField()
    reply_count = serializers.SerializerMethodField()

    def get_author_name(self, obj):
        if obj.author_id:
            return obj.author.get_full_name() or obj.author.username
        return 'Unknown user'

    def get_reply_count(self, obj):
        return getattr(obj, 'reply_count', obj.replies.count())

    document = serializers.PrimaryKeyRelatedField(
        queryset=Document.objects.all(),
        required=False,
    )

    class Meta:
        model = Comment
        fields = (
            'id',
            'document',
            'author',
            'content',
            'parent',
            'created_at',
            'author_name',
            'reply_count',
        )
        read_only_fields = (
            'id',
            'author',
            'created_at',
            'author_name',
            'reply_count',
        )


class TagSerializer(serializers.ModelSerializer):
    document_count = serializers.SerializerMethodField()

    def get_document_count(self, obj):
        return getattr(obj, 'document_count', obj.documents.count())

    class Meta:
        model = Tag
        fields = ('id', 'name', 'document_count')
        read_only_fields = ('id', 'document_count')
