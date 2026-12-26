# Limn's system latexmkrc for the build of a manuscript that holds its own latexmkrc (limn.builds.latexmk_service.latexmk_env
# points LATEXMKRCSYS here; docs/handbook/build-sync.md). latexmk reads this file where it reads the machine's system rc,
# before any other rc file and before its command line. It reads the rc files as latexmk itself would - the machine's
# system rc ($LIMN_LATEXMKRCSYS when the server had LATEXMKRCSYS set), the user's, then the project's in the folder
# latexmk runs in, each only while $auto_rc_use allows - with latexmk's own routines, and just before the manuscript's
# rc runs it sets the output modes back to latexmk's unset 0. So the machine's $pdf_mode never chooses the engine, while
# whatever the manuscript's rc sets stands; the build's -e code then makes the result a PDF.
die "Limn: this latexmk lacks the routines Limn's system rc reads the rc files with.\n"
    unless defined &read_first_rc_file_in_list && defined &process_rc_file;
# The rc files and the tools they start see the environment and the system rc list the server gave latexmk.
# latexmk 4.70 and older put this file last in the list, newer ones first.
@rc_system_files = grep { $_ ne $ENV{'LATEXMKRCSYS'} } @rc_system_files;
delete $ENV{'LATEXMKRCSYS'};
my $machine_rc = delete $ENV{'LIMN_LATEXMKRCSYS'};
$ENV{'LATEXMKRCSYS'} = $machine_rc if defined $machine_rc;
# The file read_first_rc_file_in_list reads of a list, as it picks it, and the manuscript's rc by its absolute path.
# Cwd by its full name: the latexmk of Debian 11 and of Ubuntu 20.04 (4.70, 4.67) does not import abs_path itself.
require Cwd;
my $limn_first = sub { ( grep { -e $_ && !-d $_ } @_ )[0] };
my $limn_project = $limn_first->( "./.latexmkrc", "./latexmkrc" );
$limn_project = Cwd::abs_path($limn_project) if defined $limn_project;
# The output modes go back to unset just before the manuscript's rc runs, at whichever level latexmk reads it; when that
# is the machine's system or user rc level, the modes it leaves are kept through the machine's rc files read after it.
my @limn_modes = ();
my $limn_read = sub {
    my ( $reader, @list ) = @_;
    my $next = $limn_first->(@list);
    my $own = !@limn_modes && defined $next && defined $limn_project && Cwd::abs_path($next) eq $limn_project;
    $pdf_mode = $dvi_mode = $hnt_mode = $postscript_mode = $xdv_mode = 0 if $own;
    $reader->(@list);
    @limn_modes = ( $pdf_mode, $dvi_mode, $hnt_mode, $postscript_mode, $xdv_mode ) if $own;
};
if ( defined $machine_rc ) {
    unshift @rc_system_files, $machine_rc;
    if ( -e $machine_rc ) {
        $limn_read->( \&process_rc_file, $machine_rc );
    }
    else {
        warn "$My_name: you've specified a system rc file `$machine_rc`\n",
            "   in environment variable LATEXMKRCSYS, but the file doesn't exist.\n",
            "   I won't read any system rc file.\n";
    }
}
else {
    $limn_read->( \&read_first_rc_file_in_list, @rc_system_files );
}
if ( $auto_rc_use && ( $HOME ne '' ) ) {
    my @user_rc = ();
    push @user_rc, "$XDG_CONFIG_HOME/latexmk/latexmkrc" if $XDG_CONFIG_HOME;
    push @user_rc, "$HOME/.latexmkrc" if $HOME;
    $limn_read->( \&read_first_rc_file_in_list, @user_rc );
}
if (@limn_modes) {
    ( $pdf_mode, $dvi_mode, $hnt_mode, $postscript_mode, $xdv_mode ) = @limn_modes;
}
else {
    $pdf_mode = $dvi_mode = $hnt_mode = $postscript_mode = $xdv_mode = 0;
}
read_first_rc_file_in_list( "./.latexmkrc", "./latexmkrc" ) if $auto_rc_use;
# latexmk must not read the user's and the project's rc files a second time.
$auto_rc_use = 0;
