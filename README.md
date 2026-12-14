<p align="center">
  <a href="https://www.dash0.com/?utm_source=github&utm_medium=demo-repo&utm_campaign=agentgateway-spire-demo">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset=".github/assets/dash0-logo-dark.svg">
      <img alt="Dash0" src=".github/assets/dash0-logo-light.svg" height="32">
    </picture>
  </a>
</p>

# Safeguarding MCP tool access with agentgateway and SPIRE

The companion project for Dash0's guide
[Safeguarding MCP Tool Access with agentgateway and SPIRE](https://www.dash0.com/guides/safeguard-mcp-tool-access-agentgateway-spire?utm_source=github&utm_medium=demo-repo&utm_campaign=agentgateway-spire-demo).
Two agents get SPIFFE identities from SPIRE. agentgateway sits in front of a
payments MCP server, lets the settlement agent pay up to 5,000 EUR, hides
`execute_payment` from the claims agent, and records every allow and deny as
OpenTelemetry spans and metrics. Everything runs on a local
[kind](https://kind.sigs.k8s.io/) cluster.

<!-- demo:start -->

## Versions

| Component                       | Version                                                   |
| ------------------------------- | --------------------------------------------------------- |
| agentgateway                    | v1.8.1                                                    |
| SPIRE                           | 1.16.0 (`spiffe/spire` 0.31.1, `spiffe/spire-crds` 0.6.1) |
| OpenTelemetry Collector Contrib | 0.167.0                                                   |
| MCP Python SDK                  | 2.3.0 (other Python packages in `app/Dockerfile`)         |

## Requirements

- Docker, [kind](https://kind.sigs.k8s.io/docs/user/quick-start/#installation),
  `kubectl`, Helm, and `openssl`
- Optional: an Anthropic API key, for the model route
- Optional: a Dash0 auth token, to send the telemetry to Dash0

## Run it

```bash
cp .env.template .env     # every variable is optional
./scripts/setup.sh        # cluster, collector, SPIRE, image, workloads, gateway
./scripts/verify.sh       # every case from the guide
```

`setup.sh` runs the guide's steps in order. `verify.sh` runs each call from the
guide, saves its output under `outputs/` so you can compare it with the guide,
and exits non-zero when an expected outcome doesn't happen:

```text
PASS  04-settlement-1200           \"status\": \"executed\"
PASS  05-claims-1200               tools/list: ['get_payment']
PASS  06-settlement-60000          execute_payment is limited to amounts between 0 and 5000
...
```

Read the spans the gateway and the MCP server emitted:

```bash
kubectl -n observability logs deploy/otel-collector
```

### Files

Each file is the one the guide asks you to create.

| File                          | Guide section                               |
| ----------------------------- | ------------------------------------------- |
| `collector.yaml`              | Create the cluster and a collector          |
| `spire-values.yaml`           | Give each agent an identity with SPIRE      |
| `app/`                        | Build the MCP server and the agent client   |
| `workloads.yaml`              | Deploy the MCP server and two agents        |
| `config.yaml`, `gateway.yaml` | Put agentgateway in front of the MCP server |
| `netpol.yaml`                 | Make the gateway the only way in            |
| `collector-dash0.yaml`        | Query denials in Dash0                      |

## Send it to Dash0

Set `DASH0_AUTH_TOKEN`, `DASH0_DATASET`, and `DASH0_ENDPOINT_OTLP_GRPC` in
`.env` and run `./scripts/setup.sh` again. It then applies
`collector-dash0.yaml`, which adds an OTLP exporter for
[Dash0](https://www.dash0.com/?utm_source=github&utm_medium=demo-repo&utm_campaign=agentgateway-spire-demo)
next to the debug exporter. The guide shows how to find denied tool calls per
agent identity in the Trace Explorer and with PromQL.

No Dash0 account yet?
[Start a free trial](https://www.dash0.com/sign-up?utm_source=github&utm_medium=demo-repo&utm_campaign=agentgateway-spire-demo).

## Clean up

```bash
./scripts/teardown.sh
```

<!-- demo:end -->

## About Dash0

[Dash0](https://www.dash0.com/?utm_source=github&utm_medium=demo-repo&utm_campaign=agentgateway-spire-demo)
is OpenTelemetry-native observability that closes the loop between the code
you ship and how it runs in production. You see logs, metrics and traces
together, find what broke and why, and take the fix back to your code, all
from the same signals.

Find more hands-on guides at
[dash0.com/guides](https://www.dash0.com/guides?utm_source=github&utm_medium=demo-repo&utm_campaign=agentgateway-spire-demo).

## License

Apache-2.0. See [LICENSE](LICENSE).
