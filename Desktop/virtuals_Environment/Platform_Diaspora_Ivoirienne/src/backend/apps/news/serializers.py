from rest_framework import serializers
from .models import Article, Tag


class TagSerializer(serializers.ModelSerializer):
    class Meta:
        model = Tag
        fields = ['id', 'name']


class ArticleSerializer(serializers.ModelSerializer):
    author = serializers.SerializerMethodField()
    tags = TagSerializer(many=True, read_only=True)
    tag_ids = serializers.PrimaryKeyRelatedField(
        many=True, queryset=Tag.objects.all(), write_only=True,
        source='tags', required=False,
    )

    class Meta:
        model = Article
        fields = [
            'id', 'title', 'content', 'category', 'cover_image',
            'tags', 'tag_ids', 'is_published', 'published_at',
            'author', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'author', 'published_at', 'created_at', 'updated_at']

    def get_author(self, obj):
        return {
            'id': obj.author.id,
            'first_name': obj.author.first_name,
            'last_name': obj.author.last_name,
        }
