# shellcheck shell=bash
# Under gVisor registered to tell the launcher what runs, a process whose
# first thread ends goes on in its others, and a process one of them makes
# is told as the program it is (checks/processes.py looks for both, by the
# last argument).

first_thread_ends() {
  python3 - first-thread-ends <<'PYTHON'
import ctypes
import os
import threading
import time


def fork() -> None:
    # Once the first thread has ended
    time.sleep(0.5)
    if os.fork() == 0:
        time.sleep(0.5)
        os._exit(0)
    os.wait()
    os._exit(0)


threading.Thread(target=fork).start()
ctypes.CDLL(None).pthread_exit(None)
PYTHON
}
check "a process goes on once its first thread ended" first_thread_ends
