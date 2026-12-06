# Custosphera by Doppiari development

The root owns stage 2: host configuration, virtual machines, services and the desktop shell.
The [bootstrap component](bootstrap/DEVELOPMENT.md) installs the encrypted base.
The [evidence component](evidence/DEVELOPMENT.md) records independent hardware results.

1. Read [SECURITY.md](SECURITY.md). Use [CONTRIBUTING.md](CONTRIBUTING.md) for the applicable change and publication gates.
2. Use the [engineering guide](docs/engineering/README.md) to list Fabrisphera task routes. Pass a task such as
   `secure-boot`, `predator-install`, `schemas` or `desktop` to find its inputs, source and checks.
3. For an edit, run the Fabrisphera context command with `impact platform:path/to/file`
   before selecting checks. Keep the existing stage and release gates.
4. To resume, inspect Git state and the task's existing handoff. The
   [engineering guide](docs/engineering/README.md) explains how to verify the handoff's revision.

Use the repository root as the catalog base. The guide also documents explicit
component root overrides for local development.
