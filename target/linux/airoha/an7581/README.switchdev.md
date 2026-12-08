# AN7581 PPE bridge offload

The AN7581 PPE can accelerate known unicast between the integrated switch and a separate LAN Ethernet MAC, between two eligible LAN MACs, and between a LAN port and the GDM2 optical data interface (usually `pon0`). It handles untagged and single-tagged Ethernet II frames once the bridge knows the destination MAC and the PPE has learned the matching ingress port, destination MAC, VLAN and payload EtherType. Senders on the same ingress can share that entry. All bridges share the driver's limit of 64 native entries. The integrated switch handles forwarding between its own user ports.

When native switchdev forwarding starts, the driver opens IPv4, IPv6 and the supported VLAN TPIDs in the LAN PPE's L2 EtherType denylist. This classifier setting applies to the whole LAN PPE, including ports shared with routed flow offload. The Ethernet driver also traps control traffic such as PPPoE discovery to the CPU on ports where that trap is enabled.

## Bridge discovery and filtering

The driver discovers each frame's bridge from its ingress port in the initial network namespace. For a frame received through the integrated switch, it uses the DSA user port identified by the RX metadata. The destination must resolve to an eligible egress port in that bridge's forwarding database (FDB). The driver clears the native L2 source-MAC selector and checks that the ingress port, VLAN, EtherType and destination selectors are enabled before binding. Separate bridges can therefore offload the same destination on distinct hardware ingress ports.

**Frames switched by the PPE bypass nftables bridge-family rules**, including drop rules and counters in prerouting, forward and postrouting. Installing a bridge rule leaves existing PPE bindings active and permits new ones. Frames forwarded by the Linux bridge still traverse its hooks. If those hooks must filter traffic between eligible MACs, build the kernel with `CONFIG_NET_AIROHA_SWITCHDEV` disabled.

The AN7581 and AN7583 release images disable bridge conntrack. Stateless bridge rules work on software-forwarded frames. To use bridge rules that match `ct state`, select `kmod-nf-conntrack-bridge` in a custom build.

Routed netfilter flow offload can share the same ports. Native switchdev forwarding yields to nftables netdev filters, clsact and XDP on the bridge, participating ports or DSA conduit. 802.3 length-encoded frames, blocked or isolated ports, and Wi-Fi use their existing forwarding paths. The stock image can switch eligible unicast CFM frames (EtherType `0x8902`). Custom kernels with `CONFIG_BRIDGE_CFM=y` leave this EtherType to Linux. MAC moves, FDB expiry, port state changes and device filter installation retire affected entries.

Linux owns dynamic FDB ageing. While a PPE bank has native bridge entries, keepalive mode 1 sends periodic unicast packets to the CPU with their original Ethernet headers (reason `0x13`). The Linux bridge learns the sampled source MAC on the ingress port and FDB VID and forwards the packet normally. Bridge firewall rules apply to each sampled packet. DSA supplies its usual `offload_fwd_mark` on bridged switch ports. That mark suppresses redundant egress within the integrated switch's hardware domain. GDM and PON can still forward across domains.

Keepalive mode is per bank. Sampled packets from routed flows on that bank also use the normal receive path. Traffic from A to a silent B can refresh A. B ages out on the bridge's normal schedule, and its FDB deletion retires the PPE entries that forward to it. When several senders share a hardware entry, only observed sources get refreshed.

With `vlan_filtering=0`, the bridge uses FDB VID 0 for both tagged and untagged traffic. The PPE matches the wire VID and tag type separately, including priority-tagged VID 0, and preserves each packet's PCP and DEI. Single 802.1Q tags (`0x8100`) are eligible. Single 802.1ad tags (`0x88a8`) are eligible when the frame engine's programmable TPID is also `0x8100` or `0x88a8`. A distinct programmable TPID shares the S-tag lookup bit. Stacked tags and tags claimed by a VLAN interface on the ingress port or its DSA conduit take the software path.

With `vlan_filtering=1`, the driver looks up the destination MAC in the bridge VLAN selected on ingress. Untagged and priority-tagged frames use the ingress port's PVID. Both ports must be forwarding members of that VLAN. An egress member configured as `untagged` removes the bridge tag. A tagged member emits the bridge TPID and VID. A tag with a different TPID is payload in the ingress PVID and stays intact on an untagged egress. Forwarding that needs a second tag uses software.

A retained tag carries the packet's PCP and DEI. A newly inserted tag starts with both fields zero, including when the integrated switch's DSA receive path strips a matching PVID tag before bridging. Bridges using MST use their existing forwarding paths. Enabling bridge VLAN statistics keeps PPE forwarding active. The RX/TX packet and byte counters in `bridge -s vlan show` count frames handled by Linux and exclude frames switched by the PPE. Changing VLAN membership, PVID, egress tagging or forwarding state retires stale PPE entries.

A hardware MAC-only TC redirect specifies both MAC addresses. The source-MAC selector applies to the whole PPE bank, so the driver retires destination-only switchdev entries before installing such a redirect. It restores destination-only switching once the last MAC redirect and its hardware entries are gone. Routed netfilter flowtable rules can coexist with destination-only switching.

## PON bridge ports

Add the optical data interface and the desired LAN interface or integrated switch user port to the same bridge. Both the bridge forwarding database and VLAN membership checks apply on the optical path.

| Optical service | LAN → PON | PON → LAN |
| --- | --- | --- |
| XG-PON / XGS-PON | The configured egress VLAN and PCP select the GEM port and T-CONT. | The dedicated WAN PPE can switch known unicast on data GEMs 1024 and above when the OMCC trap is active. |
| EPON | The configured LLID channel selects the bearer. | The dedicated WAN PPE can bind learned unicast data entries whose source port matches GDM2. EAPOL, OAM and MAC control, including MPCP, keep their control paths. |

On XG-PON and XGS-PON, the optical controller uses the assigned 10-bit ONU-ID as the OMCC XGEM Port-ID. Before binding a downstream entry, the driver configures the ingress frame classifier (IFC) to send GDM2 frames on XGEM Port-IDs 0–1023 to the CPU. The rule covers ONU-ID changes and also delivers any data service in that range to Linux. This depends on the IFC taking precedence over a bound PPE L2 entry. If the classifier is occupied or programming fails, downstream ITU bridge forwarding stays in software.

An untagged frame or a newly inserted VLAN tag uses PCP 0 for bearer selection. A retained tag can carry any PCP, so all eight PCP values must select the same GEM and T-CONT. Missing or ambiguous mappings use software forwarding. Replacing or withdrawing a bearer retires that interface's native entries in both directions before the new mapping takes effect.

The LAN PPE and the WAN PPE provide separate ingress keys. If optical unicast feeds the LAN PPE, the driver retires native bindings and defers switching to Linux because the four-bit source key can alias a LAN port. On switchdev startup, an already-open optical port can move to the WAN PPE when it is available. If existing flows or pending hardware retirements prevent the move, the driver retries while the port remains eligible. When a bridged optical interface qualifies for downstream offload, the driver admits IPv4, IPv6 and supported VLAN TPIDs on the WAN PPE. It restores the previous EtherType enable bits when downstream offload ends.

## Verify on the board

Generate sustained unicast traffic between hosts on different eligible MACs after both hosts have transmitted. A LAN port on the integrated switch and a LAN port on GDM4 are one example. Traffic between two ports on the integrated switch exercises DSA. The default L2 bind threshold is 30 packets per second per hardware key. Capture on the peers or use `tcpdump -p` on the bridge, because putting the bridge master in promiscuous mode prevents new native bindings. To test two bridges, give each its own eligible port pair and generate traffic on both. Substitute their names in the FDB command below.

```sh
bridge fdb show br br-lan
cat /sys/kernel/debug/ppe/config /sys/kernel/debug/ppe/bind_rate
grep 'UNB.*L2B' /sys/kernel/debug/ppe/entries
grep L2B /sys/kernel/debug/ppe/bind
conntrack -L | grep HW_OFFLOAD
```

`switchdev_l2_active` shows whether the driver started. A nonzero `switchdev_l2_tc_templates` means an explicit MAC redirect owns the lookup mode. An `UNB L2B` row shows the hardware learned the destination. Its `unb_packets` is the hardware's unbound packet count. In `hsk`, bits 31–16 hold the learned EtherType, bits 5 and 4 indicate S-tag and C-tag, and bits 3–0 identify the ingress UNI. `in_vlan` is the learned VLAN word. With both tag bits clear and TLS (bit 6) clear, the driver accepts an untagged frame even if this word is nonzero. The bridge selects the FDB VID from the ingress PVID when VLAN filtering is enabled and uses VID 0 otherwise.

`switchdev_l2_slots` counts slots owned by the bridge cache, including slots awaiting an SRAM cleanup retry. To check a non-IP EtherType, send untagged unicast frames using experimental EtherType `0x88b5` between the peers. Confirm the bound L2B entry and capture the same EtherType and payload on the receiving peer. Check bridged IPv4 and IPv6 traffic the same way and compare TTL or Hop Limit at both ends. While those bindings are active, run separate routed IPv4 and IPv6 connections and use the last command to verify that both acquire `HW_OFFLOAD`.

To verify destination sharing, place senders A and C behind the same ingress port and learn destination B on a different port. Send A → B, then C → B using the same VLAN, PCP and EtherType. Check that both original source MACs arrive at B, the same `eth=*->B` slot stays bound, and its timestamp advances when C alone sends. Repeat with another ingress port, VID or EtherType to check the scope of the entry. For a VLAN-unaware bridge, compare packets with the same wire tag when testing sharing.

Linux rejects frames with an all-zero or multicast source MAC. With the shared entry still bound, check that these frames also get dropped on each physical ingress being used. The source-MAC lookup selector does not establish whether the ingress hardware validates these addresses.

To verify keepalive learning, establish A → B with B configured as a static FDB entry on its egress port so the path stays bound. In `ppe/config`, bits 13–12 of `ppe0_table_cfg` (LAN) or `ppe1_table_cfg` (WAN) should read 1. Send numbered frames from A for longer than the bridge ageing time. Check `bridge -s fdb show br br-lan` for A as a dynamic entry on its ingress port and VID, and verify at B that each sequence number arrives once. Let another source on A's port transmit alone to B, and check that the bridge learns it while the same destination slot stays bound. Repeat in both directions across DSA, GDM and PON as available. Test a routed connection on the same bank for single delivery and the expected NAT translation.

To verify destination expiry, repeat with B learned dynamically. Silence B, including replies, and keep A transmitting. B should age out and its bound entries should disappear. Send a frame from B and check that the bridge learns B again. After the last native entry on a bank retires, its keepalive mode should read 0.

To check isolation, reuse the same source and destination MAC addresses on the second port pair. Send distinct payloads on each bridge and capture at both receiving hosts. Each host should receive only its own bridge's payload.

To verify VLAN passthrough, send single-tagged frames in both directions and check for bound L2B entries. Keep the MAC pair and VID fixed while varying PCP and DEI. Capture on the receiving wire and compare the TPID, full tag control information and payload. Repeat with a second VID and with priority-tagged VID 0. Send a double-tagged frame with the same outer VID to verify software forwarding preserves both tags. While tagged bridge traffic is active, verify that a separate routed VLAN connection still acquires `HW_OFFLOAD`.

To verify filtering, configure one eligible port as `vid 37 pvid untagged` and the other as tagged `vid 37`. Check `bridge vlan show` and `bridge fdb show br br-lan vlan 37`. Generate traffic in both directions and confirm a bound L2B entry, VLAN 37 on the trunk and untagged traffic on the access port. Remove VLAN 37 from the trunk while traffic is active and confirm the entry retires and delivery stops. To check VLAN isolation, reuse the destination MAC on another VID and verify each stream reaches its own egress.

To verify PON offload, send bidirectional unicast between a LAN host and an optical peer. Check the wildcard source and destination MAC in `ppe/bind` and confirm the delivered VLAN and optical bearer at the peer. On XG-PON or XGS-PON, use a data GEM of 1024 or higher and check for entries in both directions. With the downstream entry bound, send an OMCI request from the OLT and verify that the ONU receives it and replies. Repeat after ONU-ID reassignment. If a low-numbered data GEM is provisioned, its downstream packets should still reach Linux. On EPON, check for entries in both directions and verify OAM delivery. Change or withdraw the service mapping and check that the previous binding disappears before traffic resumes on the new bearer.
