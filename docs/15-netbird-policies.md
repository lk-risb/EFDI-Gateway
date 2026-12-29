# 15. NetBird policies and ports

A NetBird policy decides who may open a connection to whom. The destination peer enforces it and allows the replies. The second access layer is the Zenoh ACL ([doc 12](12-zenoh-admin-gui.md)).

Make each policy one-way unless both sides dial each other. A TCP policy does not allow `ping` (ICMP).

## Ports by role

| From | To | Port | Note |
|---|---|---|---|
| Edge router | gateway | 7447/tcp; 7449/udp if the QUIC listener is on | Zenoh, mutual TLS |
| Edge router | edge router | 7447/tcp, both ways | only for the edge mesh relay |
| Gateway, edge router | upstream router | 7447/tcp | or the port in the endpoint |
| Administrator | gateway | 1414/tcp, 443/tcp | web console |
| Administrator | gateway, edge router | 22/tcp | SSH |
| Gateway, edge router | step-ca | 9000/tcp | issue and renew certificates |
| Gateway | TAK Server | 8089/tcp | mutual TLS |
| Phones, WinTAK | TAK Server | 8089/tcp | |
| SitaWare | gateway | 8088/tcp (`SITAWARE_HQ_NVG_PORT`) | SitaWare polls the NVG feed |
| Gateway | SitaWare | NFFI/FFI port; port of the NVG export URL | only if you use them |
| SAPIENT sensor | gateway | `SAPIENT_LISTEN_PORT`/tcp | also set `SAPIENT_ALLOW_PEER` |
| CoT sensor | gateway | `COT_UDP_PORT`/udp or `COT_TCP_PORT`/tcp | also set `COT_ALLOW` |
| Link 16 JREAP-C source | gateway | `STANAG5516_PORT`/udp (3010) | also set `STANAG5516_ALLOW` |
| Radar (ASTERIX) | gateway | `CAT<N>_PORT`/udp | also set `CAT<N>_ALLOW` |
| All peers | DNS server | 53/udp and 53/tcp | a policy has one protocol: make two |

Port 7448 is the plain local listener. Never open it in NetBird. `ss -ltn | grep 7448` must show `127.0.0.1`.

Drone video (mediamtx: RTMP 1935/tcp, RTSP 8554/tcp, WebRTC media 8189/udp) needs a policy only if the sender or viewer is a NetBird peer.

A device that never connects, while the server logs nothing, usually has no policy. Check with `tcpdump -ni any port <port>` on the destination.
