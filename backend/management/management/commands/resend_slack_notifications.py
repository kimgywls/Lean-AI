from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone

from management.models import SlackNotification
from management.utils import deliver_slack_notification


class Command(BaseCommand):
    help = "실패했거나 일정 시간 이상 대기에 머문 Slack 알림을 다시 전송합니다."

    def add_arguments(self, parser):
        parser.add_argument(
            "--pending-age",
            type=int,
            default=60,
            help="대기 상태를 끊긴 전송으로 볼 최소 경과 시간(초). 기본 60초",
        )

    def handle(self, *args, **options):
        cutoff = timezone.now() - timedelta(seconds=options["pending_age"])
        retryable = Q(status=SlackNotification.Status.FAILED) | Q(
            status=SlackNotification.Status.PENDING, updated_at__lt=cutoff
        )
        counts = {"target": 0, "sent": 0, "failed": 0}
        last_id = 0
        # 한 건씩 잠그고 전송한다. 진행 중인 전송이 잠근 기록은 skip_locked로 건너뛴다
        while True:
            notification = deliver_slack_notification(
                SlackNotification.objects.filter(retryable, pk__gt=last_id).order_by("pk")
            )
            if notification is None:
                break
            last_id = notification.pk
            counts["target"] += 1
            counts[notification.status] += 1
            self.stdout.write(
                f"notification={notification.pk} inquiry={notification.inquiry_id} "
                f"status={notification.status} attempts={notification.attempts}"
            )
        self.stdout.write(
            self.style.SUCCESS(
                f"재전송 대상 {counts['target']}건: 성공 {counts['sent']}건, 실패 {counts['failed']}건"
            )
        )
