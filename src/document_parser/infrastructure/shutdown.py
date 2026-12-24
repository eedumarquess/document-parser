import asyncio
import signal


def stop_on_signal() -> asyncio.Event:
    """Event set by Ctrl+C or by `docker stop`. Works on Windows, unlike loop.add_signal_handler."""
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signal_number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signal_number, lambda *_: loop.call_soon_threadsafe(stop.set))
    return stop
