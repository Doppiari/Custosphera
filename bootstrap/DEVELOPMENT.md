# Custosphera by Doppiari · encrypted host installation

This checkout owns the base installer, encrypted storage handoff and development ISO.
Start with [SECURITY.md](SECURITY.md) and [CONTRIBUTING.md](CONTRIBUTING.md).
Use [release gates](docs/release-gates.md) for physical acceptance and [the ISO guide](iso/README.md)
for image work. The entry points are [bootstrap](bootstrap) and [verify.sh](verify.sh).

For shared investigation, open the product root's [DEVELOPMENT.md](../DEVELOPMENT.md).
From there, `fabrisphera.context route` lists the available task routes.
Useful routes here include `secure-boot`, `predator-install`, `storage-handoff` and `iso`.
Hardware results are owned by the independent evidence component.

The [installation experience](docs/installation-experience.md) describes the
read-only CLI/GUI and current V1 acceptance boundaries.
