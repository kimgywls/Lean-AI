# inquiries/utils.py

import threading

import requests
from django.conf import settings
from django.db import connection, transaction

from .models import SlackNotification


class SlackSendError(Exception):
    """Slack 전송 실패"""


def send_slack_notification(inquiry):
    """Slack으로 문의 알림 전송 (실패 시 SlackSendError)"""
    message = f"""
📩 *새 문의가 접수되었습니다!*
*이름:* {inquiry.name}
*이메일:* {inquiry.email}
*회사:* {inquiry.company or '-'}
*전화번호:* {inquiry.phone or '-'}
*서비스 유형:* {inquiry.service_type or '-'}
*관심 분야:* {inquiry.interest or '-'}
*문의 내용:*\n{inquiry.message}
"""

    payload = {"text": message}
    webhook_url = settings.SLACK_WEBHOOK_URL

    if not webhook_url:
        print("⚠️ SLACK_WEBHOOK_URL이 설정되지 않았습니다.")
        raise SlackSendError("SLACK_WEBHOOK_URL이 설정되지 않았습니다.")

    try:
        response = requests.post(webhook_url, json=payload, timeout=10)
        response.raise_for_status()
        print("✅ Slack 알림 전송 성공")
    except requests.exceptions.RequestException as e:
        print(f"❌ Slack 전송 실패: {e}")
        raise SlackSendError(str(e)) from e
    except Exception as e:
        print(f"❌ 예상치 못한 오류: {e}")
        raise SlackSendError(repr(e)) from e


def deliver_slack_notification(queryset):
    """queryset에서 잠글 수 있는 기록 1건을 골라 전송하고 상태를 갱신한다.

    전송하는 동안 행 잠금을 유지하므로, 다른 전송(스레드·재전송 명령)은
    skip_locked로 이 기록을 건너뛴다. 처리한 기록을 반환하고, 대상이 없으면 None.
    """
    with transaction.atomic():
        notification = (
            queryset.select_for_update(skip_locked=True, of=("self",))
            .select_related("inquiry")
            .first()
        )
        if notification is None:
            return None
        notification.attempts += 1
        try:
            send_slack_notification(notification.inquiry)
        except SlackSendError as e:
            notification.status = SlackNotification.Status.FAILED
            notification.last_error = str(e)
        else:
            notification.status = SlackNotification.Status.SENT
            notification.last_error = ""
        notification.save(update_fields=["status", "attempts", "last_error", "updated_at"])
        return notification


def _send_in_background(notification_id):
    try:
        deliver_slack_notification(
            SlackNotification.objects.filter(pk=notification_id, status=SlackNotification.Status.PENDING)
        )
    except Exception as e:
        # 기록은 대기 상태로 남고 재전송 명령의 대상이 된다
        print(f"❌ Slack 알림 처리 오류(notification={notification_id}): {e!r}")
    finally:
        connection.close()


def start_slack_notification(notification_id):
    """커밋 후 응답 경로 밖(별도 스레드)에서 Slack 전송을 시작한다.

    non-daemon 스레드: 워커가 정상 종료(SIGTERM)될 때 인터프리터가 이 스레드를 기다리므로
    진행 중인 전송(최대 requests timeout 10초)이 끝까지 처리된다.
    """
    threading.Thread(
        target=_send_in_background,
        args=(notification_id,),
        name=f"slack-notification-{notification_id}",
        daemon=False,
    ).start()
