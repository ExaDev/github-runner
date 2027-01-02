#!/usr/bin/perl
# Usage: colima_vm.pl <profile>
#
# Prints what `colima list --profile <profile> --json` would print for the profile's VM, one JSON line {"name", "status", "cpus", "memory"} and one key of its own, "address", read from the Lima instance files instead of through colima. colima asks the VM's Lima host agent, and an agent that stops answering makes `colima list` and `colima status` hang while the VM keeps running and its Docker socket keeps answering, so a reading through colima then hangs or misreads a running VM. These files answer whatever the agent does.
#
# Colima keeps each profile as a Lima instance under <colima home>/_lima, where the home is COLIMA_HOME or, without it, ~/.colima: the instance is `colima` for the default profile and `colima-<profile>` for another. Its lima.yaml holds the vCPUs and memory the VM was started with (`colima start` given new sizes while the VM runs writes them to the profile's colima.yaml and leaves the VM and lima.yaml as they are), and its vz.pid or qemu.pid names the VM's process while the VM runs. status is Running while either pid file names a live process and Stopped otherwise; memory is in bytes, parsed as Lima parses it (go-units RAMInBytes: an optional k, m, g, t or p, any case, optionally followed by i and b, every multiplier a power of 1024); cpus or memory is null when lima.yaml does not set it. address is null for a profile that is not set to have a network address (network.address in its colima.yaml), and otherwise whether the VM was started with the interface that carries it, col0, which Colima adds to lima.yaml at every start and leaves out, with a warning only, when the profile's network bridge did not start; it does not say whether that interface then got a DHCP lease. mounts, a key of this script's own, is the host folders the VM was started with, each {"location", "mountPoint", "writable"} as lima.yaml gives it, with an empty mountPoint for a folder at its own path. A profile with no instance directory prints nothing, as colima lists no such profile.
#
# Exit status: 0 read (or no such profile), 2 misuse, or a lima.yaml whose cpus or memory is not a value Lima takes.
use strict;
use warnings;

if (@ARGV != 1 || $ARGV[0] eq '') {
  print STDERR "usage: colima_vm.pl <profile>\n";
  exit 2;
}
my $profile = $ARGV[0];
my $home = (defined $ENV{COLIMA_HOME} && $ENV{COLIMA_HOME} ne '') ? $ENV{COLIMA_HOME} : "$ENV{HOME}/.colima";
my $instance = $home . '/_lima/' . ($profile eq 'default' ? 'colima' : "colima-$profile");
exit 0 unless -d $instance;

my ($cpus, $memory, $interface) = ('null', 'null', 0);
my ($section, @mounts) = ('');
if (open(my $config, '<', "$instance/lima.yaml")) {
  while (my $line = <$config>) {
    $section = $1 if $line =~ /^([A-Za-z]\w*):/;
    if ($section eq 'mounts' && $line =~ /^\s*(-\s+)?(location|mountPoint|writable):\s*(.*?)\s*$/) {
      my ($first, $key, $value) = ($1, $2, unquote($3));
      push @mounts, {} if defined $first;
      $mounts[-1]{$key} = $value;
      next;
    }
    # Top-level keys only: an indented cpus or memory belongs to another mapping.
    if ($line =~ /^cpus:\s*(.*?)\s*$/) {
      my $value = unquote($1);
      if ($value !~ /^[0-9]+$/) {
        print STDERR "colima_vm.pl: $instance/lima.yaml gives cpus as '$value', not a whole number\n";
        exit 2;
      }
      $cpus = $value + 0;
    } elsif ($line =~ /^memory:\s*(.*?)\s*$/) {
      my $value = unquote($1);
      my %power = ('' => 0, k => 1, m => 2, g => 3, t => 4, p => 5);
      if ($value !~ /^([0-9]+(?:\.[0-9]+)?) ?([kmgtp]?)i?b?$/i) {
        print STDERR "colima_vm.pl: $instance/lima.yaml gives memory as '$value', which is not a size Lima takes\n";
        exit 2;
      }
      $memory = int($1 * 1024**$power{lc $2});
    } elsif ($line =~ /^\s*(?:-\s+)?interface:\s*(.*?)\s*$/ && unquote($1) eq 'col0') {
      $interface = 1;
    }
  }
  close $config;
}

# network.address of the profile's own configuration, a key of the top-level network block.
my $address = 'null';
if (open(my $config, '<', "$home/$profile/colima.yaml")) {
  my $block = '';
  while (my $line = <$config>) {
    $block = $1 if $line =~ /^([A-Za-z]\w*):/;
    next unless $block eq 'network' && $line =~ /^\s+address:\s*(.*?)\s*$/ && unquote($1) eq 'true';
    $address = $interface ? 'true' : 'false';
  }
  close $config;
}

my $status = 'Stopped';
for my $file ('vz.pid', 'qemu.pid') {
  open(my $handle, '<', "$instance/$file") or next;
  my $pid = <$handle>;
  close $handle;
  next unless defined $pid;
  $pid =~ s/\s+//g;
  # A process of another user answers kill 0 with EPERM, which still means it is alive.
  if ($pid =~ /^[0-9]+$/ && $pid > 0 && (kill(0, $pid) || $!{EPERM})) {
    $status = 'Running';
    last;
  }
}

my $name = escaped($profile);
my @folders;
# A named variable, not $_: the role passes this program to perl -e through Ansible's command module, which puts the environment's value of a variable of that name in its place.
for my $mount (@mounts) {
  my ($location, $point, $writable) = (escaped($mount->{location}), escaped($mount->{mountPoint} // ''), ($mount->{writable} // '') eq 'true' ? 'true' : 'false');
  push @folders, qq({"location":"$location","mountPoint":"$point","writable":$writable});
}
my $mounts = join ',', @folders;
print qq({"name":"$name","status":"$status","cpus":$cpus,"memory":$memory,"address":$address,"mounts":[$mounts]}\n);
exit 0;

# Text as the inside of a JSON string.
sub escaped {
  my ($text) = @_;
  $text =~ s/(["\\])/\\$1/g;
  return $text;
}

# A YAML scalar without its quotes, as Lima writes a string it quotes, or without the comment after a plain one.
sub unquote {
  my ($value) = @_;
  if ($value =~ /^"((?:[^"\\]|\\.)*)"/) {
    ($value = $1) =~ s/\\(.)/$1/g;
  } elsif ($value =~ /^'((?:[^']|'')*)'/) {
    ($value = $1) =~ s/''/'/g;
  } else {
    $value =~ s/\s+#.*$//;
  }
  return $value;
}
