import ipaddress

PRIVATE_NETWORKS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("169.254.0.0/16"),
)


class NetworkValidationError(ValueError):
    """Raised when a requested discovery network is not supported."""


def validate_scan_network(cidr: str) -> ipaddress.IPv4Network:
    value = cidr.strip()
    if not value:
        raise NetworkValidationError("A network CIDR must be provided")
    if "/" not in value:
        raise NetworkValidationError(
            "Provide an explicit IPv4 CIDR, for example 192.168.1.0/24"
        )

    try:
        network = ipaddress.ip_network(value, strict=True)
    except ValueError as error:
        raise NetworkValidationError(f"Invalid network CIDR: {error}") from error

    if not isinstance(network, ipaddress.IPv4Network):
        raise NetworkValidationError("IPv6 scanning is not supported")
    if network.prefixlen < 24:
        raise NetworkValidationError(
            "Network is too large; supported networks must be /24 or smaller"
        )
    if not any(network.subnet_of(allowed) for allowed in PRIVATE_NETWORKS):
        raise NetworkValidationError(
            "Only private or link-local IPv4 networks are supported for scanning"
        )
    return network
