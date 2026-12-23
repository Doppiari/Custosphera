# Custosphera documentation

New here? Read the [project page](../README.md), then the
[setup guide](../evidence/SETUP.md).

![The Machines page: the five networks, and one Machine in each](media/machines.png)

*The Machines page, drawn from this repository with made-up demo data.*

## Use it

- [Create your first Machine](first-machine.md)
- [The desktop](desktop.md) and [its shell](hyperlab-shell.md)
- [The workstation inside a Machine](guest-workspace-shell.md)
- [Build a reusable image](golden-image-workbench.md)
- [Prepare a Windows image](windows-image-workshop.md) or
  [one from a Linux ISO](linux-iso-workshop.md)
- [Troubleshooting](../evidence/TROUBLESHOOTING.md) and [FAQ](../evidence/FAQ.md)

## Run the host

- [Playbook map](playbooks.md): what to run, and when
- [Supported laptops](hardware-profiles.md)
- [Networks: ownership and drift](network-reconciliation.md)
- [Who may use the GPU](gpu-handoff-policy.md)
- [Secure Boot on the Nitro](nitro-secure-boot-acceptance.md)
- Nitro fans and keyboard: [driver](nitro-sense.md),
  [service](nitro-control-backend.md), [panel](nitro-control-panel.md)
- Services: [how they work](service-vm-contract.md),
  [reserved names](service-slots.md), [Jellyfin](jellyfin-appliance.md)

## Understand it

- [Threat model](threat-model.md)
- [Performance and security limits](performance-security-contract.md)
- [The parts and their order](brick-catalog.md)
- [Images, Templates and Machines](c10-machine-factory-contract.md),
  [in the Control Center](golden-image-control-center-contract.md)
- [Trust colours](visual-trust-contract.md), [themes](theme-system.md) and
  [wallpapers](wallpaper-art-direction.md)
- [GPU acceleration in the Arch workstation](arch-dev-acceleration.md)
- [Design decisions](adr/README.md)

## Follow the project

- [What's new](../CHANGELOG.md)
- [How to contribute](../CONTRIBUTING.md) and the
  [development guide](../DEVELOPMENT.md)
- [Roadmap](roadmap.md)
- [Draft notes for version 1](release-notes-v1.md)
- [How a release is tested](release-evidence.md), and the
  [Nitro GPU test plan](nitro-arch-dev-vfio-campaign.md)
- [Faults found so far](../problems/README.md)
- [First audit of the project](historical-audit-m0.md), kept as history
