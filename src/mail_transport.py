"""日报和告警共用的 SMTP 投递逻辑。告警路径仅依赖标准库。"""
import logging
import smtplib
import ssl

logger = logging.getLogger(__name__)


class DeliveryUnknown(RuntimeError):
    """SMTP 发送途中中断或只接受部分收件人，自动重试可能重复投递。"""


def deliver(msg, host, port, username, password, sender, recipients):
    sending = False
    server = None
    try:
        # 连接到SMTP服务器
        logger.info(f"正在连接到 {host}:{port}")

        # 使用适当的连接方式
        if port == 465:
            # 使用SSL连接
            context = ssl.create_default_context()
            server = smtplib.SMTP_SSL(host, port, context=context, timeout=30)
            logger.info("使用SSL连接")
        else:
            # 使用TLS连接
            server = smtplib.SMTP(host, port, timeout=30)
            server.starttls(context=ssl.create_default_context())
            logger.info("使用TLS连接")

        # 登录
        logger.info("正在登录邮箱")
        server.login(username, password)

        # 发送邮件
        logger.info("正在发送邮件")
        text = msg.as_string()
        sending = True
        refused = server.sendmail(sender, recipients, text)
        if refused:
            raise DeliveryUnknown("部分收件人被拒收，请先核对投递情况")
        sending = False

        return True
    except DeliveryUnknown:
        raise
    except Exception as exc:
        # 发送 DATA 后断线可能已经被接受，只有明确拒收才可以直接重试。
        if sending and not isinstance(exc, (smtplib.SMTPResponseException, smtplib.SMTPRecipientsRefused)):
            raise DeliveryUnknown("邮件投递状态不明，请核对收件箱") from exc
        raise
    finally:
        # 安全关闭连接
        if server is not None:
            try:
                server.quit()
            except Exception:
                try:
                    server.close()
                except Exception:
                    pass
