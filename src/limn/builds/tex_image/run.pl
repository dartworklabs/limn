# Runs one tool inside a Limn TeX container (limn.builds.tex_container_service): perl run.pl <tool> [argument...]
#
# Limn ends a tool that runs too long by killing the docker client it started, which leaves the tool itself running in
# the container. The client holds this script's standard input open, so its end means the client is gone: then the
# tool's whole process group is killed (pdflatex under latexmk too). The tool reads nothing from standard input.
use strict;
use warnings;
use POSIX ();

my $tool = fork();
die "fork: $!\n" unless defined $tool;
if ( $tool == 0 ) {
    setpgrp( 0, 0 );
    open( STDIN, '<', '/dev/null' ) or POSIX::_exit(126);
    { no warnings 'exec'; exec { $ARGV[0] } @ARGV; }
    print STDERR "$ARGV[0]: $!\n";
    POSIX::_exit(127);
}
setpgrp( $tool, $tool );    # both sides set it, so the group exists before the watcher can kill it
my $watcher = fork();
if ( !defined $watcher ) {
    kill 'KILL', -$tool;
    die "fork: $!\n";
}
if ( $watcher == 0 ) {
    close(STDOUT);
    close(STDERR);
    my $ignored;
    1 while sysread( STDIN, $ignored, 4096 );
    kill 'KILL', -$tool;
    POSIX::_exit(0);
}
waitpid( $tool, 0 );
my $status = $?;
kill 'KILL', $watcher;
waitpid( $watcher, 0 );
exit( ( $status & 127 ) ? 128 + ( $status & 127 ) : $status >> 8 );
