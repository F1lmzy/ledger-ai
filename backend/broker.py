"""Local fixed-operation broker. Only this host service gets Docker access."""

import asyncio
import os
import tempfile
from pathlib import Path

from backend.frames import receive_results, send_request
from backend.sandbox import LIMIT, launch

slots = asyncio.Semaphore(2)


async def handle(reader, writer):
    try:
        async with asyncio.timeout(LIMIT), slots:
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                await receive_results(reader, root, inputs=True)
                async with asyncio.TaskGroup() as tasks:
                    job = tasks.create_task(launch(root))
                    closed = tasks.create_task(reader.read(1))
                    await asyncio.wait([job, closed], return_when=asyncio.FIRST_COMPLETED)
                    if closed.done():
                        job.cancel()
                        return
                    closed.cancel()
                await send_request(root, writer, results=True)
    except (TimeoutError, OSError, EOFError, ValueError, ExceptionGroup):
        # Never log received filenames, bytes or validation traces.
        pass
    finally:
        writer.close()


async def serve():
    os.umask(0o077)
    if address := os.getenv("PROCESSOR_BIND"):
        from ipaddress import ip_address
        from backend.launcher_tls import PORT, context

        if not ip_address(address).is_private or ip_address(address).is_unspecified:
            raise ValueError("Use a private launcher interface")
        async with await asyncio.start_server(
            handle, address, PORT, ssl=context(server=True), ssl_handshake_timeout=5
        ) as server:
            await server.serve_forever()
        return
    path = Path(os.environ["PROCESSOR_DIR"]) / "processor.sock"
    async with await asyncio.start_unix_server(handle, path) as server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(serve())
