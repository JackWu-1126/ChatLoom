import httpx


class ChannelError(Exception):
    """A channel API (LINE, Meta) refused or failed to deliver a message.

    Optional progress, so a caller that sends to many people can tell who was already reached. All default to
    "nothing accepted", so `raise LineError("down")` keeps working and means no progress information:
      accepted_ids    LINE multicast: user ids for which at least one message was accepted before the failure.
      partial_ids     the subset of accepted_ids that did not get every message.
      accepted_count  messages accepted for the people in partial_ids (LINE) or for the one recipient (Meta).
      uncertain       True when the failure was a connection problem (timeout, reset): the last request may or
                      may not have been delivered. Such a request is counted as not accepted.
    """

    def __init__(
        self,
        message: str = "",
        *,
        accepted_ids: list[str] | None = None,
        partial_ids: list[str] | None = None,
        accepted_count: int = 0,
        uncertain: bool = False,
    ):
        super().__init__(message)
        self.accepted_ids: list[str] = list(accepted_ids or [])
        self.partial_ids: list[str] = list(partial_ids or [])
        self.accepted_count = accepted_count
        self.uncertain = uncertain


def connection_message(service: str, path: str, exc: Exception) -> str:
    """Why a request failed without an HTTP answer. Only the exception type is used: the message of an httpx error can
    contain the request URL (Meta's carries the access token) and a bad-header error can quote the token itself."""
    kind = "連線失敗" if isinstance(exc, httpx.HTTPError) else "傳送時發生錯誤"
    return f"{service} {path} {kind}（{type(exc).__name__}），結果不明，可能已送達"
