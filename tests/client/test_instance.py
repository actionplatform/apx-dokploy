import unittest

from apx_dokploy.client.instance import blocks_of, is_within, network_of


class NetworkTest(unittest.TestCase):
    def test_one_instance_has_one_name(self):
        for url in (
            "https://Dokploy.test",
            "https://dokploy.test/",
            " https://dokploy.test:443/dashboard ",
            "http://dokploy.test:80",
            "dokploy.test",
        ):
            self.assertEqual(network_of(url), "dokploy:dokploy.test")

    def test_a_port_of_its_own_is_kept(self):
        self.assertEqual(
            network_of("http://203.0.113.7:3000"), "dokploy:203.0.113.7:3000"
        )
        self.assertEqual(
            network_of("http://[2001:DB8::7]:3000"), "dokploy:[2001:db8::7]:3000"
        )

    def test_no_url_has_no_network(self):
        for url in ("", "https://", "https://a:port", "https://[x"):
            self.assertEqual(network_of(url), "")


class BlocksTest(unittest.TestCase):
    def test_an_address_is_a_block_of_one(self):
        self.assertEqual(
            blocks_of(["8.8.8.8", "2606:4700::7", "8.8.8.8"]),
            ("2606:4700::7/128", "8.8.8.8/32"),
        )

    def test_any_that_is_not_public_is_none_at_all(self):
        for address in ("", "10.0.0.4", "server.test", "2606:4700::7%x"):
            self.assertEqual(blocks_of(["8.8.8.8", address]), ())

    def test_an_address_within_a_block(self):
        self.assertTrue(is_within("8.8.8.8", ["2606:4700::/32", "8.8.8.0/24"]))
        self.assertFalse(is_within("8.8.4.4", ["8.8.8.0/24"]))
        self.assertFalse(is_within("server.test", ["8.8.8.0/24"]))


if __name__ == "__main__":
    unittest.main()
