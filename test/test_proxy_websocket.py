import asyncio
import unittest

import aiohttp
import aiohttp.web

from asabdiscovery.proxy.handler import ProxyWebHandler
from asabdiscovery.proxy.ws import (
	build_backend_ws_url,
	http_base_url_to_ws,
	websocket_subprotocols_from_header,
)


class MockDiscoveryService:

	def __init__(self, base_urls):
		self.BaseUrls = base_urls

	async def locate(self, **kwargs):
		return set(self.BaseUrls)


class _MockApp:

	def __init__(self):
		self.WebContainer = type("WebContainer", (), {"WebApp": aiohttp.web.Application()})()


async def _backend_websocket(request):
	ws = aiohttp.web.WebSocketResponse()
	await ws.prepare(request)
	async for msg in ws:
		if msg.type == aiohttp.WSMsgType.TEXT:
			await ws.send_str("echo:" + msg.data)
		elif msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.ERROR):
			break
	return ws


class ProxyWebSocketTest(unittest.IsolatedAsyncioTestCase):

	async def asyncSetUp(self):
		self.BackendApp = aiohttp.web.Application()
		self.BackendApp.router.add_get("/mytenant/pubsub", _backend_websocket)
		self.BackendRunner = aiohttp.web.AppRunner(self.BackendApp)
		await self.BackendRunner.setup()
		self.BackendSite = aiohttp.web.TCPSite(self.BackendRunner, "127.0.0.1", 0)
		await self.BackendSite.start()
		self.BackendPort = self.BackendSite._server.sockets[0].getsockname()[1]
		self.BackendBase = "http://127.0.0.1:{}".format(self.BackendPort)

		mock_app = _MockApp()
		self.Discovery = MockDiscoveryService([self.BackendBase])
		self.ProxyHandler = ProxyWebHandler(mock_app, self.Discovery)
		self.ProxyRunner = aiohttp.web.AppRunner(mock_app.WebContainer.WebApp)
		await self.ProxyRunner.setup()
		self.ProxySite = aiohttp.web.TCPSite(self.ProxyRunner, "127.0.0.1", 0)
		await self.ProxySite.start()
		self.ProxyPort = self.ProxySite._server.sockets[0].getsockname()[1]

	async def asyncTearDown(self):
		await self.ProxyRunner.cleanup()
		await self.BackendRunner.cleanup()

	async def test_websocket_proxy_relays_messages(self):
		proxy_ws_url = "ws://127.0.0.1:{}/~/instance_id/test-instance-1/mytenant/pubsub".format(
			self.ProxyPort
		)
		async with aiohttp.ClientSession() as session:
			async with session.ws_connect(proxy_ws_url) as ws:
				await ws.send_str("hello")
				reply = await asyncio.wait_for(ws.receive(), timeout=5.0)
				self.assertEqual(reply.type, aiohttp.WSMsgType.TEXT)
				self.assertEqual(reply.data, "echo:hello")


class WebSocketHelperTest(unittest.TestCase):

	def test_http_base_url_to_ws(self):
		self.assertEqual(http_base_url_to_ws("http://host:1"), "ws://host:1")
		self.assertEqual(http_base_url_to_ws("https://host:1"), "wss://host:1")

	def test_build_backend_ws_url(self):
		url = build_backend_ws_url("http://127.0.0.1:9", "t/ws", "a=1")
		self.assertEqual(url, "ws://127.0.0.1:9/t/ws?a=1")

	def test_websocket_subprotocols_from_header(self):
		self.assertEqual(
			websocket_subprotocols_from_header("foo, access_token_abc "),
			("foo", "access_token_abc"),
		)


if __name__ == "__main__":
	unittest.main()
