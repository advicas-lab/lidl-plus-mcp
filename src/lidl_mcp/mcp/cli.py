import argparse
import logging
import sys

from lidl_mcp.mcp.server import create_mcp_server


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="lidl-mcp",
        description="Servidor MCP modular para Lidl Plus (stdio local o Streamable HTTP).",
    )
    parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http"],
        default="stdio",
        help="Transporte MCP a utilizar (por defecto: stdio).",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Host para streamable-http (por defecto: 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="Puerto para streamable-http (por defecto: 8000).",
    )
    parser.add_argument(
        "--allow-all-hosts",
        action="store_true",
        help="Desactiva la protección DNS rebinding en modo streamable-http (útil detrás de proxies).",
    )
    args = parser.parse_args()

    # En modo stdio, nunca escribir logs en stdout (rompería el protocolo JSON-RPC)
    logging.basicConfig(
        stream=sys.stderr,
        level=logging.INFO,
        format="%(levelname)s %(name)s: %(message)s",
    )

    is_http = args.transport == "streamable-http"
    server = create_mcp_server(
        host=args.host,
        port=args.port,
        stateless_http=is_http,
        disable_dns_rebinding=args.allow_all_hosts,
    )
    server.run(transport=args.transport)


if __name__ == "__main__":
    main()
