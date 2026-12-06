from rest_framework import serializers

from collabdocs.models import Document, DocumentVersion, Workspace
from collabdocs.serializers.tags import normalize_tag_name, validate_tag_name


class DocumentSerializer(serializers.ModelSerializer):
    workspace = serializers.PrimaryKeyRelatedField(
        queryset=Workspace.objects.all(),
    )
    workspace_name = serializers.CharField(
        source='workspace.name',
        read_only=True,
    )
    created_by = serializers.PrimaryKeyRelatedField(read_only=True)
    tags = serializers.SlugRelatedField(
        many=True,
        read_only=True,
        slug_field='name',
    )
    latest_version_number = serializers.SerializerMethodField()
    comment_count = serializers.SerializerMethodField()

    class Meta:
        model = Document
        fields = (
            'id',
            'title',
            'content',
            'workspace',
            'workspace_name',
            'created_by',
            'status',
            'updated_at',
            'tags',
            'latest_version_number',
            'comment_count',
        )
        read_only_fields = (
            'id',
            'created_by',
            'updated_at',
            'tags',
            'workspace_name',
            'latest_version_number',
            'comment_count',
        )

    def get_latest_version_number(self, obj):
        return obj.version_counter

    def get_comment_count(self, obj):
        count = getattr(obj, 'comment_count', None)
        if count is None:
            count = obj.comments.count()
        return count

    def validate_title(self, value):
        title = ' '.join(value.split())
        if len(title) < 3:
            raise serializers.ValidationError(
                'Title must be at least 3 characters long.'
            )
        return title

    def validate(self, attrs):
        instance = self.instance
        workspace = attrs.get('workspace')

        if instance is not None and workspace is not None:
            if workspace.pk != instance.workspace_id:
                raise serializers.ValidationError(
                    {'workspace': 'A document cannot be moved to another workspace.'}
                )

        target_workspace = workspace or (instance.workspace if instance else None)
        if target_workspace is not None and not target_workspace.is_active:
            raise serializers.ValidationError(
                {
                    'workspace': (
                        'This workspace is inactive. Documents cannot be '
                        'created or edited in it.'
                    )
                }
            )
        return attrs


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
        normalized = []
        for raw_name in tags:
            normalized.append(validate_tag_name(normalize_tag_name(raw_name)))
        return list(dict.fromkeys(normalized))