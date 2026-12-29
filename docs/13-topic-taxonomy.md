# 13. Topic taxonomy

## The key

```
{prefix}/{pod}/{domain}/{source}/{modality}/{affiliation}/{entity}/{type}/{id}[/{view}]/tracks/v1
```

```
xx/org/gateway1/air/partner-adsb/adsb/civ/aircraft/b738/ly-abc/tracks/v1
xx/org/gateway1/air/010-042/radar/unknown/aircraft/unknown/cat48-010-042-4211/sapient/tracks/v1
```

| Segment | Meaning | Values |
|---|---|---|
| `prefix` | organisation prefix (`NAMESPACE_PREFIX`) | `xx/org` |
| `pod` | publishing pod (`PARTNER_NAMESPACE`) | `gateway1` |
| `domain` | physical domain | `air`, `land`, `sea`, `space`, `env` |
| `source` | who observed it: sensor or feed | `010-042`, `partner-adsb` |
| `modality` | how it was observed | see below |
| `affiliation` | posture | `civ`, `mil`, `friendly`, `hostile`, `neutral`, `unknown` |
| `entity` | kind of thing | `aircraft`, `uav`, `vessel`, `person`, `vehicle`, `unit`, `sensor` |
| `type` | specific type; `unknown` if the sensor cannot know | `b738` |
| `id` | stable identity | first of `registration`, `icao24`, `mmsi`, `uid`, `callsign`, `track_num`, `track_number`, `radar_id`, `object_id` |

Published track keys always end in `/tracks/v1`. C2 layers and federation subscribe on that tail. `semantic_topic()` in `transformer/protocols/vendors/random/track_views.py` builds the key: a publisher gives the part up to `entity`, and the function adds `type` and `id`.

## Views

| Key | Payload | Encoding |
|---|---|---|
| `…/{id}/tracks/v1` | flat JSON, the working view | `application/json` |
| `…/{id}/sapient/tracks/v1` | BSI Flex 335 v2 `SapientMessage` | `application/protobuf;…SapientMessage` |
| `…/{id}/proto/tracks/v1` | per-protocol protobuf, full detail | `application/protobuf;<Message.full_name>` |
| `…/{id}/asterix/tracks/v1` | air tracks only, ASTERIX CAT 062: position, altitude, time, velocity, call sign, squawk, track number (up to 4095); no uid, affiliation or source. `EFDI_ASTERIX_VIEW=0` turns it off; `ASTERIX_OUT_SAC`, `ASTERIX_OUT_SIC` set the source | `application/octet-stream` |
| `…/{id}/raw/tracks/v1` | original bytes in a `RawEnvelope` | `application/protobuf;…RawEnvelope` |

## Source and modality

`source` says who reported. Two feeds or two radars must stay distinct. `modality` says how it was sensed, which is what a C2 consumer filters on. For ASTERIX the source is `{SAC:03d}-{SIC:03d}` from each record.

Modality values follow the SAPIENT `NodeType` (`radar`, `lidar`, `camera`, `seismic`, `acoustic`, `passive_rf`, `human`, and others), plus `adsb`, `mlat`, `c2`, `telemetry`, `fused`, `unknown`.

| ASTERIX category | modality |
|---|---|
| CAT-010, 034, 048 | `radar` |
| CAT-021 | `adsb` |
| CAT-020 | `mlat` |
| CAT-062 | `fused` |

An incoming SAPIENT node's `NodeType` sets its modality.

## Other key families

| Key | Meaning |
|---|---|
| `{prefix}/{pod}/_meta/alive/<service>` | liveliness token of a running feed; draws the pod as a node on the topology map (`compose/control/presence.py`) |
| `{prefix}/{pod}/@topology` | topology fact of the gateway |

## Subscribe

| Key expression | Gives |
|---|---|
| `**/air/**` | everything airborne |
| `**/radar/**` | everything sensed by radar |
| `**/010-042/**` | one radar |
| `**/hostile/**` | hostile contacts |
| `…/{id}/sapient/tracks/v1` | one object, SAPIENT |
| `**/sapient/tracks/v1` | every object, SAPIENT |

A trailing `/**` includes the `tracks/v1` tail. A radar names itself, so use `*` in the source segment (`…/air/*/radar/**`).

## Limits

- A track whose `type` becomes known later moves to a new key.
- There is one key for each object, so storage keeps one last value per object.
- A subscription by modality can match your own output. `fusion` rejects its own prefix.

The router ACL keeps data keys under `${DATA_TOPIC_ROOT}/**`.
