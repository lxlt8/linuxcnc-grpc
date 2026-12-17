"""Polls LinuxCNC's error channel and fans out messages to `StreamErrors` clients."""

from __future__ import annotations

import logging
import queue
import threading
import time
from typing import Callable

from proto.linuxcnc.status import message_pb2
from python.backend.interfaces import (
    ErrorChannel,
    LinuxCncConstants,
    NotFoundError,
)

logger = logging.getLogger(__name__)


class ErrorReader:
    """Reads queued operator/NML messages from `linuxcnc.error_channel`."""

    def __init__(
        self,
        error_channel: ErrorChannel,
        constants: LinuxCncConstants,
        clock_ms: Callable[[], int] | None = None,
    ) -> None:
        self._error_channel = error_channel
        self._clock_ms = clock_ms or (lambda: int(time.time() * 1000))
        self._message_type_map: dict[int, int] = {
            constants.OPERATOR_ERROR: message_pb2.MESSAGE_TYPE_OPERATOR_ERROR,
            constants.OPERATOR_TEXT: message_pb2.MESSAGE_TYPE_OPERATOR_TEXT,
            constants.OPERATOR_DISPLAY: message_pb2.MESSAGE_TYPE_OPERATOR_DISPLAY,
            constants.NML_ERROR: message_pb2.MESSAGE_TYPE_NML_ERROR,
            constants.NML_TEXT: message_pb2.MESSAGE_TYPE_NML_TEXT,
            constants.NML_DISPLAY: message_pb2.MESSAGE_TYPE_NML_DISPLAY,
        }

    def poll_message(self) -> message_pb2.SystemMessage | None:
        """Pop the next error from the channel, returning `None` if empty."""
        item = self._error_channel.poll()
        if item is None:
            return None

        kind, text = item
        if kind in self._message_type_map:
            msg_type = self._message_type_map[kind]
            msg_text = text
        else:
            msg_type = message_pb2.MESSAGE_TYPE_NML_DISPLAY
            msg_text = (
                f"Unrecognized error {kind}: {text}"
                if text
                else f"Unrecognized error {kind}"
            )

        return message_pb2.SystemMessage(
            message=msg_text,
            type=msg_type,
            timestamp_millis=self._clock_ms(),
        )

    def read_error(self) -> message_pb2.SystemMessage:
        """Pop the next error from the channel or raise `NotFoundError` if empty."""
        msg = self.poll_message()
        if msg is None:
            raise NotFoundError("No pending LinuxCNC error message.")
        return msg


class ErrorBroadcaster:
    """Fans out `linuxcnc.error_channel` messages to all active `StreamErrors` clients.

    Only polls the error channel while at least one subscriber is connected, so unary
    `ReadError` calls remain undisturbed when no streams are active.
    """

    def __init__(
        self,
        error_reader: ErrorReader,
        poll_interval_s: float = 0.05,
        max_queue_size: int = 256,
    ) -> None:
        self._error_reader = error_reader
        self._poll_interval_s = poll_interval_s
        self._max_queue_size = max_queue_size
        self._lock = threading.Lock()
        self._subscribers: set[queue.Queue[message_pb2.SystemMessage | None]] = set()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def subscribe(self) -> queue.Queue[message_pb2.SystemMessage | None]:
        sub_queue: queue.Queue[message_pb2.SystemMessage | None] = queue.Queue(
            maxsize=self._max_queue_size
        )
        with self._lock:
            if self._stop_event.is_set():
                sub_queue.put_nowait(None)
                return sub_queue
            self._subscribers.add(sub_queue)
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(
                    target=self._poll_loop,
                    name="linuxcnc-error-broadcaster",
                    daemon=True,
                )
                self._thread.start()
        return sub_queue

    def unsubscribe(
        self, sub_queue: queue.Queue[message_pb2.SystemMessage | None]
    ) -> None:
        with self._lock:
            self._subscribers.discard(sub_queue)

    def shutdown(self) -> None:
        self._stop_event.set()
        with self._lock:
            subscribers = list(self._subscribers)
            self._subscribers.clear()
            thread = self._thread
        for sub_queue in subscribers:
            try:
                sub_queue.put_nowait(None)
            except queue.Full:
                pass
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)

    def _publish(self, msg: message_pb2.SystemMessage) -> None:
        with self._lock:
            subscribers = list(self._subscribers)
        for sub_queue in subscribers:
            try:
                sub_queue.put_nowait(msg)
            except queue.Full:
                logger.warning("Dropping error message for slow StreamErrors subscriber")

    def _poll_loop(self) -> None:
        while not self._stop_event.is_set():
            with self._lock:
                if not self._subscribers:
                    return
            try:
                msg = self._error_reader.poll_message()
            except Exception:
                logger.exception("Error polling LinuxCNC error channel")
                self._stop_event.wait(self._poll_interval_s)
                continue

            if msg is not None:
                self._publish(msg)
            else:
                self._stop_event.wait(self._poll_interval_s)
