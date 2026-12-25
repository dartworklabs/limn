# Answers one tool call after another inside Limn's `read` container, so a call costs no new docker client
# (limn.builds.tex_sessions_service). On standard input a request is "<seconds> <bytes>\n" and that many bytes, the tool
# and its arguments separated by NUL. On standard output the answer is "<status> <late> <bytes out> <bytes err> <packed>\n",
# then the tool's two outputs. A tool still running after <seconds> is killed with its process group and <late> is 1.
# <packed> is 0, or the length of the first output as sent: a page picture is 6 MB of mostly white, which takes longer
# through Docker than to draw, so a long output goes as a zlib stream where this Perl has the module.
use strict;
use warnings;
use Errno ();
use POSIX ();

binmode(STDIN);
binmode(STDOUT);
$| = 1;

my $PACK_FROM = 1 << 16;    # bytes of output from which packing is worth its time
my $packs     = eval { require Compress::Raw::Zlib; 1 };

sub packed {    # a text as a zlib stream, or '' when it goes as it is
    my ($text) = @_;
    return '' if !$packs || length($text) < $PACK_FROM;
    my $zlib = Compress::Raw::Zlib::Deflate->new( -Level => 1, -AppendOutput => 1 ) or return '';
    my $sent = '';
    return '' if $zlib->deflate( $text, $sent ) != 0 || $zlib->flush($sent) != 0;
    return $sent;
}

sub whole {    # a file's bytes from its start
    my ($file) = @_;
    seek( $file, 0, 0 );
    local $/ = undef;
    my $text = <$file>;
    return defined $text ? $text : '';
}

while ( defined( my $head = <STDIN> ) ) {
    my ( $seconds, $size ) = $head =~ /\A(\d+) (\d+)\n\z/ or exit 1;
    my $request = '';
    read( STDIN, $request, $size ) == $size or exit 1;
    my @command = split( /\0/, $request, -1 );
    open( my $out, '+>', undef ) or exit 1;
    open( my $err, '+>', undef ) or exit 1;
    binmode($out);
    binmode($err);
    my $tool = fork();
    exit 1 unless defined $tool;
    if ( $tool == 0 ) {
        setpgrp( 0, 0 );
        open( STDIN, '<', '/dev/null' ) or POSIX::_exit(126);
        open( STDOUT, '>&', $out ) or POSIX::_exit(126);
        open( STDERR, '>&', $err ) or POSIX::_exit(126);
        { no warnings 'exec'; exec { $command[0] } @command; }
        POSIX::_exit(127);
    }
    setpgrp( $tool, $tool );
    my $late = 0;
    local $SIG{ALRM} = sub { $late = 1; kill 'KILL', -$tool; };
    alarm( $seconds || 1 );
    1 while waitpid( $tool, 0 ) == -1 && $!{EINTR};
    my $status = $?;
    alarm(0);
    $status = ( $status & 127 ) ? 128 + ( $status & 127 ) : $status >> 8;
    my ( $said, $warned ) = ( whole($out), whole($err) );
    my $sent = packed($said);
    print join( ' ', $status, $late, length($said), length($warned), length($sent) ), "\n",
      length($sent) ? $sent : $said, $warned;
}
