import logging
import os
import threading
import time


logger = logging.getLogger(__name__)

# A brief glitch usually clears straight away, so try a few times at once.
SEND_ATTEMPTS = 3
SEND_ATTEMPT_DELAY = 0.02


class i2c_control:
    def __init__(self, bus=None):
        if bus is None:
            if os.name == "nt":
                logger.warning(
                    "I2C is unavailable on Windows; point changes will be local only"
                )
            else:
                try:
                    from smbus2 import SMBus
                except ModuleNotFoundError as error:
                    if error.name != "smbus2":
                        raise
                    from smbus import SMBus

                try:
                    bus = SMBus(1)
                except FileNotFoundError as error:
                    logger.warning(
                        "I2C bus 1 is unavailable (%s); point changes will be local only",
                        error,
                    )
        self.bus = bus
        # Points whose last message failed: {(node, point): wanted state}.
        # Only the newest state is kept, so a retry never undoes a later change.
        self._failed = {}
        # Clicks and the background retry run on different threads.
        self._lock = threading.Lock()

    def SendState(self, node, point, state):
        #node = 0,1,2,3
        #point = 0,1,2,3,4,5,6,7
        #state = 0,1
        node, point, state = int(node), int(point), int(state)
        if self.bus is None:
            return

        with self._lock:
            # Don't hold up clicks with repeat attempts on a board that is
            # already known to be silent.
            attempts = 1 if self._is_failing(node) else SEND_ATTEMPTS
            self._send(node, point, state, attempts)

    def RetryFailed(self):
        """Resend failed messages. Returns True if any got through."""
        with self._lock:
            silent_nodes = set()
            recovered = False
            for (node, point), state in list(self._failed.items()):
                if node in silent_nodes:
                    continue
                if self._send(node, point, state, attempts=1):
                    recovered = True
                else:
                    silent_nodes.add(node)
            return recovered

    def FailedPoints(self):
        """The (node, point) addresses still waiting to be confirmed."""
        with self._lock:
            return set(self._failed)

    def _is_failing(self, node):
        return any(failed_node == node for failed_node, _ in self._failed)

    def _send(self, node, point, state, attempts):
        #Format = binary bits [state][node][point]
        address = node << 4
        message = (state << 6) + address + point
        was_failing = self._is_failing(node)

        for attempt in range(attempts):
            if attempt:
                time.sleep(SEND_ATTEMPT_DELAY)
            try:
                self.write_to_arduino(address, message)
            except OSError as error:
                last_error = error
                continue
            self._failed.pop((node, point), None)
            if was_failing and not self._is_failing(node):
                logger.warning("Board %d is responding again", node)
            return True

        self._failed[(node, point)] = state
        if not was_failing:
            logger.warning(
                "Board %d (I2C address 0x%02X) is not responding (%s); "
                "its point changes will be retried",
                node,
                address,
                last_error,
            )
        return False

    def write_to_arduino(self, address, value):
        self.bus.write_i2c_block_data(address, 0, [value])
