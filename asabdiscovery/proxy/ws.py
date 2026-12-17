import asyncio
import logging

import aiohttp
import aiohttp.web

L = logging.getLogger(__name__)


def is_websocket_request(request) -> bool:
	"""
	Return True when the request is a WebSocket upgrade (same rules as ASAB auth utils).
	"""
	if request.headers.get(aiohttp.hdrs.UPGRADE, "").casefold() != "websocket":
		return False

	connection_header = request.headers.get(aiohttp.hdrs.CONNECTION)
	if not connection_header:
		return False

	for value in connection_header.casefold().split(","):
		if value.strip() == "upgrade":
			return True

	return False


# HTTP headers that must not be forwarded to the backend WebSocket handshake.
_WS_SKIP_REQUEST_HEADERS = frozenset({
	aiohttp.hdrs.HOST.casefold(),
	aiohttp.hdrs.CONNECTION.casefold(),
	aiohttp.hdrs.UPGRADE.casefold(),
	aiohttp.hdrs.CONTENT_LENGTH.casefold(),
	"sec-websocket-key",
	"sec-websocket-version",
	"sec-websocket-extensions",
	"sec-websocket-accept",
})


def http_base_url_to_ws(http_url: str) -> str:
	"""
	Convert a discovery locate URL (http/https) to a WebSocket scheme URL.
	"""
	if http_url.startswith("https://"):
		return "wss://" + http_url[len("https://"):]
	if http_url.startswith("http://"):
		return "ws://" + http_url[len("http://"):]
	raise ValueError("Expected http:// or https:// base URL, got {!r}".format(http_url))


def websocket_subprotocols_from_header(header_value) -> tuple:
	if not header_value:
		return ()
	return tuple(
		part.strip()
		for part in header_value.split(",")
		if part.strip()
	)


def filter_headers_for_backend_ws(client_headers) -> dict:
	"""
	Forward client headers that backends may need for auth or tracing.
	WebSocket handshake headers are handled by aiohttp ClientSession.ws_connect().
	"""
	result = {}
	for name, value in client_headers.items():
		if name.casefold() in _WS_SKIP_REQUEST_HEADERS:
			continue
		if name.casefold() == "sec-websocket-protocol":
			continue
		result[name] = value
	return result


def build_backend_ws_url(http_base_url: str, proxy_path: str, query_string: str) -> str:
	ws_base = http_base_url_to_ws(http_base_url)
	url = "{}/{}".format(ws_base.rstrip("/"), proxy_path)
	if query_string:
		url = "{}?{}".format(url, query_string)
	return url


async def relay_websockets(ws_client: aiohttp.web.WebSocketResponse, ws_backend: aiohttp.ClientWebSocketResponse):
	"""
	Bidirectional WebSocket relay until one side closes or errors.
	"""

	async def forward(source, dest, from_client: bool):
		try:
			async for msg in source:
				if msg.type == aiohttp.WSMsgType.TEXT:
					await dest.send_str(msg.data)
				elif msg.type == aiohttp.WSMsgType.BINARY:
					await dest.send_bytes(msg.data)
				elif msg.type == aiohttp.WSMsgType.PING:
					await dest.ping(msg.data)
				elif msg.type == aiohttp.WSMsgType.PONG:
					await dest.pong(msg.data)
				elif msg.type in (
					aiohttp.WSMsgType.CLOSE,
					aiohttp.WSMsgType.CLOSING,
					aiohttp.WSMsgType.ERROR,
				):
					break
		except (asyncio.CancelledError, ConnectionResetError):
			pass
		finally:
			if from_client:
				await ws_backend.close()
			else:
				await ws_client.close()

	client_task = asyncio.create_task(forward(ws_client, ws_backend, True))
	backend_task = asyncio.create_task(forward(ws_backend, ws_client, False))

	done, pending = await asyncio.wait(
		{client_task, backend_task},
		return_when=asyncio.FIRST_COMPLETED,
	)
	for task in pending:
		task.cancel()
	await asyncio.gather(*pending, return_exceptions=True)
	await asyncio.gather(*done, return_exceptions=True)
