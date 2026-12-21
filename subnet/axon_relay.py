"""Forward a Windows IPv6 listener to an Orbital miner in WSL NAT mode."""

import argparse
import asyncio
import ipaddress


async def pipe(source, destination):
    while chunk := await source.read(16_384):
        destination.write(chunk)
        await destination.drain()
    if destination.can_write_eof():
        destination.write_eof()


async def serve(address, port, miner_port):
    limit = asyncio.Semaphore(32)

    async def forward(reader, writer):
        upstream = None
        try:
            if limit.locked():
                return
            async with limit:
                peer, upstream = await asyncio.wait_for(
                    asyncio.open_connection("127.0.0.1", miner_port), 5,
                )
                async with asyncio.timeout(110):
                    async with asyncio.TaskGroup() as tasks:
                        tasks.create_task(pipe(reader, upstream))
                        tasks.create_task(pipe(peer, writer))
        except (TimeoutError, OSError, ExceptionGroup):
            pass
        finally:
            if upstream:
                upstream.close()
            writer.close()

    server = await asyncio.start_server(forward, address, port)
    print(f"Orbital axon listening on [{address}]:{port}", flush=True)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--address", type=ipaddress.IPv6Address, required=True)
    parser.add_argument("--port", type=int, default=8091)
    parser.add_argument("--miner-port", type=int, default=18091)
    args = parser.parse_args()
    if not args.address.is_global or not all(1 <= p <= 65535 for p in (args.port, args.miner_port)):
        parser.error("a global IPv6 address and valid TCP ports are required")
    asyncio.run(serve(str(args.address), args.port, args.miner_port))
