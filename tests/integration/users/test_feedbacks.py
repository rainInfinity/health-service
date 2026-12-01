"""验证反馈用例的归属、已求值分页和真实事务并发一致性。"""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, close_old_connections, connection, connections
from django.utils import timezone
from health_service.application.feedback_exceptions import FeedbackAlreadyReplied, FeedbackInputInvalid, FeedbackNotFound
from health_service.application.feedbacks import create_feedback, list_manager_feedbacks, list_user_feedbacks, read_manager_feedback, read_user_feedback, reply_feedback
from health_service.models import Feedback
from health_service.schemas.responses.feedbacks import to_feedback_page_response, to_feedback_response


@pytest.fixture
def owners():
    """建立互不相同的提交者及管理人员。"""
    users = get_user_model()
    return (
        users.objects.create_user(username="feedback-usecase-user"),
        users.objects.create_user(username="feedback-usecase-other"),
        users.objects.create_user(username="feedback-usecase-manager", is_staff=True),
    )


def _create(user, channel="android-cn", **kwargs):
    """使用默认合法输入创建反馈。"""
    return create_feedback(user_id=user.pk, channel=channel, category="problem", content="  正文\n", **kwargs)


@pytest.mark.django_db
def test_stable_pages_are_scoped_and_fully_evaluated(owners, django_assert_num_queries):
    """同秒提交以主键倒序，分页计数不混入他人或其他渠道。"""
    user, other, _ = owners
    own = [_create(user) for _ in range(3)]
    _create(other)
    _create(user, "wxapp")
    moment = timezone.now()
    Feedback.objects.all().update(created_at=moment)
    page = list_user_feedbacks(user_id=user.pk, channel="android-cn", offset=1, limit=1)
    assert page.total == 3
    assert [item.feedback_id for item in page.items] == [own[1].feedback_id]
    first = list_user_feedbacks(user_id=user.pk, channel="android-cn", limit=2)
    assert [item.feedback_id for item in first.items] == [own[2].feedback_id, own[1].feedback_id]
    empty = list_user_feedbacks(user_id=user.pk, channel="android-cn", offset=50)
    assert empty.items == [] and empty.total == 3
    detail = read_user_feedback(user_id=user.pk, channel="android-cn", feedback_id=own[0].feedback_id)
    with django_assert_num_queries(0):
        assert to_feedback_page_response(page).model_dump(by_alias=True)["items"][0]["reply"] is None
        assert to_feedback_response(detail).model_dump(by_alias=True)["content"] == "正文"
        assert page.model_dump()["total"] == 3
    for owner, channel in ((other, "android-cn"), (user, "wxapp")):
        with pytest.raises(FeedbackNotFound):
            read_user_feedback(user_id=owner.pk, channel=channel, feedback_id=own[0].feedback_id)
    assert list_manager_feedbacks(channel="android-cn").total == 4
    assert list_manager_feedbacks().total == 5
    assert read_manager_feedback(feedback_id=own[0].feedback_id).user_id == user.pk


@pytest.mark.django_db
def test_normalization_and_maximum_boundaries(owners):
    """长度按去空白后的正文验证，可选空白信息归一为空值。"""
    user, _, _ = owners
    result = create_feedback(user_id=user.pk, channel="android-cn", category="suggestion", content="  " + "中" * 2000 + "\n", contact="\t", app_version="  ")
    assert result.content == "中" * 2000
    assert result.contact is result.app_version is None
    result = _create(user, contact="x" * 200, app_version="v" * 64)
    assert len(result.contact) == 200 and len(result.app_version) == 64


@pytest.mark.django_db
@pytest.mark.parametrize("changes", [
    {"content": "\n　\t"}, {"content": "x" * 2001}, {"category": "invalid"},
    {"contact": "x" * 201}, {"app_version": "x" * 65}, {"channel": "manager"},
])
def test_invalid_create_does_not_persist(owners, changes):
    """用例边界拒绝非法输入且不产生反馈。"""
    user, _, _ = owners
    values = dict(user_id=user.pk, channel="android-cn", category="other", content="正文")
    with pytest.raises(FeedbackInputInvalid):
        create_feedback(**(values | changes))
    assert Feedback.objects.count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize("offset,limit", [(-1, 20), (0, 0), (0, 101), (False, 1)])
def test_invalid_pagination_is_rejected(owners, offset, limit):
    """普通和管理用例使用相同的严格分页边界。"""
    user, _, _ = owners
    with pytest.raises(FeedbackInputInvalid):
        list_user_feedbacks(user_id=user.pk, channel="wxapp", offset=offset, limit=limit)
    with pytest.raises(FeedbackInputInvalid):
        list_manager_feedbacks(offset=offset, limit=limit)


@pytest.mark.django_db
def test_reply_is_single_immutable_and_projection_is_evaluated(owners, django_assert_num_queries):
    """回复内容规范化且重复操作不能覆盖原有内容及时间。"""
    user, _, manager = owners
    feedback = _create(user)
    reply = reply_feedback(feedback_id=feedback.feedback_id, manager_id=manager.pk, content="  答复\n")
    assert reply.content == "答复"
    for content in ("答复", "不同答复"):
        with pytest.raises(FeedbackAlreadyReplied):
            reply_feedback(feedback_id=feedback.feedback_id, manager_id=manager.pk, content=content)
    stored = Feedback.objects.get(pk=feedback.feedback_id)
    assert stored.reply_content == "答复" and stored.replied_at == reply.replied_at
    assert stored.replied_by_id == manager.pk
    detail = read_user_feedback(user_id=user.pk, channel="android-cn", feedback_id=feedback.feedback_id)
    with django_assert_num_queries(0):
        public = to_feedback_response(detail).model_dump(by_alias=True)
        assert set(public["reply"]) == {"content", "repliedAt"}
        assert public["reply"]["content"] == "答复"
        assert "status" not in public and "userId" not in public and "repliedBy" not in public


@pytest.mark.django_db(transaction=True)
def test_reply_database_failure_rolls_back_all_fields(owners):
    """真实触发器在写入后失败时，三个回复字段与审计时间一起回滚。"""
    user, _, manager = owners
    feedback = _create(user)
    previous_time = Feedback.objects.get(pk=feedback.feedback_id).updated_at
    with connection.cursor() as cursor:
        cursor.execute("CREATE FUNCTION health_test_fail_reply() RETURNS trigger AS $$ BEGIN RAISE EXCEPTION 'forced reply failure' USING ERRCODE = '23514'; END; $$ LANGUAGE plpgsql")
        cursor.execute("CREATE TRIGGER health_test_fail_reply AFTER UPDATE ON health_feedback FOR EACH ROW EXECUTE FUNCTION health_test_fail_reply()")
    try:
        with pytest.raises(IntegrityError):
            reply_feedback(feedback_id=feedback.feedback_id, manager_id=manager.pk, content="私密答复")
    finally:
        with connection.cursor() as cursor:
            cursor.execute("DROP TRIGGER health_test_fail_reply ON health_feedback")
            cursor.execute("DROP FUNCTION health_test_fail_reply()")
    stored = Feedback.objects.get(pk=feedback.feedback_id)
    assert stored.reply_content is stored.replied_by_id is stored.replied_at is None
    assert stored.updated_at == previous_time


@pytest.mark.django_db(transaction=True)
def test_concurrent_replies_commit_at_most_one(owners):
    """两个独立数据库连接同时争抢反馈，只有一个完成唯一回复。"""
    user, _, manager = owners
    feedback = _create(user)
    barrier = Barrier(2)

    def respond(content):
        """在独立连接中同步发起回复并清理连接。"""
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            try:
                result = reply_feedback(feedback_id=feedback.feedback_id, manager_id=manager.pk, content=content)
            except FeedbackAlreadyReplied:
                return "conflict", None
            return "created", result
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(respond, ("第一条", "第二条")))
    assert sorted(outcome[0] for outcome in outcomes) == ["conflict", "created"]
    winner = next(result for status, result in outcomes if status == "created")
    stored = Feedback.objects.get(pk=feedback.feedback_id)
    assert stored.reply_content == winner.content
    assert stored.replied_at == winner.replied_at
    assert stored.replied_by_id == manager.pk


@pytest.mark.django_db
@pytest.mark.parametrize("content", ["", "  \n", "x" * 2001])
def test_invalid_reply_leaves_all_fields_null(owners, content):
    """非法回复不会留下任何部分数据。"""
    user, _, manager = owners
    feedback = _create(user)
    with pytest.raises(FeedbackInputInvalid):
        reply_feedback(feedback_id=feedback.feedback_id, manager_id=manager.pk, content=content)
    stored = Feedback.objects.get(pk=feedback.feedback_id)
    assert stored.reply_content is stored.replied_by_id is stored.replied_at is None
    with pytest.raises(FeedbackNotFound):
        reply_feedback(feedback_id=feedback.feedback_id + 1000, manager_id=manager.pk, content="合法回复")
