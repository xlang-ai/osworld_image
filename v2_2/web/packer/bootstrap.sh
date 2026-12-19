#!/bin/bash
# Provisioning reassigns UID 1000 and kills ubuntu sessions.
set -eu
groupadd -g 2000 oswbuild
useradd -m -u 2000 -g oswbuild -s /bin/bash oswbuild
echo 'oswbuild ALL=(ALL) NOPASSWD: ALL' >/etc/sudoers.d/oswbuild
chmod 0440 /etc/sudoers.d/oswbuild
install -d -m 0700 -o oswbuild -g oswbuild /home/oswbuild/.ssh
install -m 0600 -o oswbuild -g oswbuild /home/ubuntu/.ssh/authorized_keys /home/oswbuild/.ssh/
