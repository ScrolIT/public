#!/bin/bash
set -euxo pipefail

dnf update -y
dnf install -y docker

systemctl enable --now docker

# Hibernation writes the RAM image into a swap file on the root volume, and
# hibinit-agent is what reserves that file and points the kernel at its offset.
# The standard AL2023 image ships the agent and the minimal one does not, so
# install it either way: dnf is a no-op when it is already present. The agent
# only sizes the swap file on the first boot, which is this one. IMDS says
# whether the instance really was launched with hibernation configured, so this
# script still works when var.hibernation_enabled is false.
imds_token=$(curl -fsSL -X PUT "http://169.254.169.254/latest/api/token" \
  -H "X-aws-ec2-metadata-token-ttl-seconds: 60")
hibernation=$(curl -fsSL -H "X-aws-ec2-metadata-token: $imds_token" \
  "http://169.254.169.254/latest/meta-data/hibernation/configured" || echo false)
if [ "$hibernation" = true ]; then
  dnf install -y ec2-hibinit-agent
  systemctl enable --now hibinit-agent
fi

# Compose v2 is a docker CLI plugin, not part of the docker package, so it has
# to be installed separately. AL2023 repositories do not carry it:
#   $ dnf install -y docker-compose-plugin
#   No match for argument: docker-compose-plugin
# so install the released binary instead. Set COMPOSE_VERSION to a tag
# (e.g. v2.39.1) to pin it instead of tracking the latest release.
COMPOSE_VERSION=latest
if [ "$COMPOSE_VERSION" = latest ]; then
  compose_url="https://github.com/docker/compose/releases/latest/download/docker-compose-linux-$(uname -m)"
else
  compose_url="https://github.com/docker/compose/releases/download/${COMPOSE_VERSION}/docker-compose-linux-$(uname -m)"
fi
install -d -m 0755 /usr/local/lib/docker/cli-plugins
curl -fsSL -o /usr/local/lib/docker/cli-plugins/docker-compose "$compose_url"
chmod 0755 /usr/local/lib/docker/cli-plugins/docker-compose

# Fails the boot script if the plugin does not work, so a broken install shows
# up in the cloud-init log instead of at deploy time.
docker compose version

# Let ec2-user run docker without sudo.
usermod -aG docker ec2-user
