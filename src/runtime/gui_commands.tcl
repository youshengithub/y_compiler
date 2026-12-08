namespace eval yc {
    variable next 0
    variable signal 0
    variable events
    variable widgets
    variable checks
    variable panels
    variable timeouts
    variable images
    variable chooser_dirs
}

wm withdraw .

proc yc::expire {window} {
    variable timeouts
    variable signal
    set timeouts($window) 1
    incr signal
}

proc yc::click {window event} {
    variable events
    variable signal
    if {[info exists events($window)] && [llength $events($window)] < 256} {
        lappend events($window) $event
        incr signal
    }
}

proc yc::entry_submit {path window event} {
    if {[$path instate !disabled]} { yc::click $window $event }
}

proc yc::activate_row {rows window event {y -1}} {
    if {$y >= 0} {
        set index [$rows nearest $y]
        set box [$rows bbox $index]
        if {$box eq {}} { return }
        lassign $box left top width height
        if {$y < $top || $y >= $top + $height} { return }
        $rows selection clear 0 end
        $rows selection set $index
        $rows activate $index
    }
    if {[$rows curselection] ne {}} { yc::click $window $event }
}

proc yc::forget_widgets {path} {
    variable widgets
    variable checks
    variable panels
    variable images
    foreach id [array names widgets] {
        if {$widgets($id) eq $path || [string match "$path.*" $widgets($id)]} {
            unset widgets($id)
            unset -nocomplain checks($id) panels($id)
            if {[info exists images($id)]} {
                image delete $images($id)
                unset images($id)
            }
        }
    }
}

proc yc::close {window} {
    variable events
    variable signal
    variable chooser_dirs
    set path .w$window
    if {![winfo exists $path]} { return -1 }
    destroy $path
    unset -nocomplain events($window)
    unset -nocomplain chooser_dirs($window)
    yc::forget_widgets $path
    incr signal
    return 0
}

proc yc::text_points {text capacity} {
    set characters [split $text {}]
    if {[llength $characters] >= $capacity} { return -2 }
    set points {}
    foreach character $characters {
        lappend points [lindex [scan $character %c] 0]
    }
    return $points
}

proc yc::preview {id widget path} {
    variable images
    if {$path eq {}} {
        $widget configure -image {}
        if {[info exists images($id)]} {
            image delete $images($id)
            unset images($id)
        }
        return 0
    }

    set source [file normalize $path]
    if {![file isfile $source] || [file size $source] > 8388608} { return -1 }
    set stream [open $source rb]
    try {
        binary scan [read $stream 24] H* header
    } finally {
        ::close $stream
    }
    if {[string length $header] == 48 && [string range $header 0 15] eq "89504e470d0a1a0a" &&
        [string range $header 24 31] eq "49484452"} {
        set format png
        scan [string range $header 32 39] %x width
        scan [string range $header 40 47] %x height
    } elseif {[string length $header] >= 20 && [string range $header 0 11] in {474946383761 474946383961}} {
        set format gif
        scan "[string range $header 14 15][string range $header 12 13]" %x width
        scan "[string range $header 18 19][string range $header 16 17]" %x height
    } else {
        return -1
    }
    if {$width < 1 || $height < 1 || $width > 4096 || $height > 4096} { return -1 }

    set picture [image create photo]
    set thumbnail [image create photo]
    set failed [catch {
        $picture read $source -format $format
        set factor [expr {max(1, ([image width $picture] + 319) / 320, ([image height $picture] + 199) / 200)}]
        $thumbnail copy $picture -subsample $factor $factor
        $widget configure -image $thumbnail
    }]
    image delete $picture
    if {$failed} { image delete $thumbnail; return -1 }
    if {[info exists images($id)]} { image delete $images($id) }
    set images($id) $thumbnail
    return 0
}

proc yc::call {service a b c text} {
    variable next
    variable events
    variable widgets
    variable checks
    variable panels
    variable signal
    variable timeouts
    variable chooser_dirs
    switch -- $service {
        48 {
            set id [incr next]
            toplevel .w$id
            wm title .w$id $text
            wm geometry .w$id "${a}x${b}"
            wm protocol .w$id WM_DELETE_WINDOW [list yc::close $id]
            set events($id) {}
            return $id
        }
        49 {
            set window $a
            set parent .w$a
            set horizontal 0
            if {[info exists panels($a)]} {
                lassign $panels($a) window horizontal
                set parent $widgets($a)
            }
            if {![winfo exists $parent]} { return -1 }
            set id [incr next]
            set path $parent.c$id
            if {$b == 1} {
                ttk::label $path -text $text
            } elseif {$b == 2} {
                ttk::button $path -text $text -command [list yc::click $window $c]
            } elseif {$b == 3} {
                ttk::entry $path
                $path insert 0 $text
                if {$c > 0} {
                    bind $path <Return> [list yc::entry_submit $path $window $c]
                }
            } elseif {$b == 4} {
                set checks($id) 0
                ttk::checkbutton $path -text $text -variable ::yc::checks($id)
                if {$c > 0} {
                    $path configure -command [list yc::click $window $c]
                }
            } elseif {$b == 6} {
                ttk::progressbar $path -orient horizontal -mode determinate -maximum 100 -value 0
            } elseif {$b == 7} {
                ttk::frame $path
                set panels($id) [list $window [expr {$c & 1}]]
            } elseif {$b == 8} {
                ttk::label $path -anchor center
            } else {
                ttk::frame $path
                listbox $path.rows -height 8 -exportselection 0 \
                    -yscrollcommand [list $path.vertical set] \
                    -xscrollcommand [list $path.horizontal set]
                ttk::scrollbar $path.vertical -orient vertical -command [list $path.rows yview]
                ttk::scrollbar $path.horizontal -orient horizontal -command [list $path.rows xview]
                grid $path.rows $path.vertical -sticky nsew
                grid $path.horizontal -column 0 -row 1 -sticky ew
                grid columnconfigure $path 0 -weight 1
                grid rowconfigure $path 0 -weight 1
                if {$c > 0} {
                    bind $path.rows <<ListboxSelect>> [list yc::click $window $c]
                }
            }
            set side [expr {$horizontal ? "left" : "top"}]
            set pad [expr {[info exists panels($a)] ? 4 : 12}]
            if {$b == 5 || $b == 8 || ($b == 7 && $c in {0 3})} {
                pack $path -side $side -padx $pad -pady 5 -expand 1 -fill both
            } elseif {$b == 3 && !$horizontal} {
                pack $path -side $side -padx $pad -pady 5 -fill x
            } elseif {$b == 6 || $b == 7} {
                pack $path -side $side -padx $pad -pady 5 -fill x
            } else {
                pack $path -side $side -padx $pad -pady 5 -anchor w
            }
            set widgets($id) $path
            return $id
        }
        50 - 51 - 106 {
            update
            if {$service == 106 && $b > 0 && [info exists events($a)] && ![llength $events($a)]} {
                set timeouts($a) 0
                set timer [after $b [list yc::expire $a]]
                try {
                    while {[info exists events($a)] && ![llength $events($a)] && !$timeouts($a)} {
                        vwait yc::signal
                    }
                } finally {
                    after cancel $timer
                    unset -nocomplain timeouts($a)
                }
            } elseif {$service == 51} {
                while {[info exists events($a)] && ![llength $events($a)]} {
                    vwait yc::signal
                }
            }
            if {![winfo exists .w$a]} { return -2 }
            if {![llength $events($a)]} { return 0 }
            set event [lindex $events($a) 0]
            set events($a) [lrange $events($a) 1 end]
            return $event
        }
        52 {
            return [yc::close $a]
        }
        53 - 54 - 55 {
            if {![info exists widgets($a)]} { return -1 }
            set path $widgets($a)
            if {$service == 53} {
                if {[winfo class $path] eq "TEntry"} {
                    set disabled [$path instate disabled]
                    if {$disabled} { $path state !disabled }
                    try {
                        $path delete 0 end
                        $path insert 0 $text
                    } finally {
                        if {$disabled} { $path state disabled }
                    }
                } else {
                    $path configure -text $text
                }
            } elseif {$service == 54} {
                destroy $path
                yc::forget_widgets $path
            } else {
                $path invoke
            }
            return 0
        }
        56 {
            if {![info exists widgets($a)]} { return -1 }
            set path $widgets($a)
            if {[winfo class $path] ne "TEntry"} { return -1 }
            return [yc::text_points [$path get] $b]
        }
        57 - 58 {
            if {![info exists checks($a)]} { return -1 }
            if {$service == 57} { return $checks($a) }
            set checks($a) $b
            return 0
        }
        110 {
            if {![info exists widgets($a)]} { return -1 }
            set path $widgets($a)
            if {[winfo class $path] ne "TEntry" || [$path instate disabled]} { return -1 }
            focus $path
            return 0
        }
        113 {
            if {![winfo exists .w$a]} { return -1 }
            set initial [pwd]
            if {[info exists chooser_dirs($a)]} { set initial $chooser_dirs($a) }
            set options [list -parent .w$a -initialdir $initial]
            if {$text ne {}} { lappend options -initialfile $text }
            if {$b == 0} {
                set chosen [tk_getOpenFile {*}$options]
            } else {
                set chosen [tk_getSaveFile -confirmoverwrite 1 {*}$options]
            }
            if {$chosen eq {}} { return -3 }
            set chooser_dirs($a) [file dirname $chosen]
            return [yc::text_points $chosen $c]
        }
        114 {
            if {![info exists widgets($a)]} { return -1 }
            set widget $widgets($a)
            if {[winfo class $widget] ne "TLabel"} { return -1 }
            return [yc::preview $a $widget $text]
        }
        108 {
            if {![info exists widgets($a)]} { return -1 }
            set path $widgets($a)
            switch -- [winfo class $path] {
                TButton - TCheckbutton - TEntry {
                    if {$b == 0} { $path state disabled } else { $path state !disabled }
                    return 0
                }
                default { return -1 }
            }
        }
        101 {
            if {![info exists widgets($a)]} { return -1 }
            set path $widgets($a)
            if {[winfo class $path] ne "TProgressbar"} { return -1 }
            $path configure -value $b -maximum $c
            return 0
        }
        59 - 60 - 61 - 62 - 63 - 123 {
            if {![info exists widgets($a)]} { return -1 }
            set rows $widgets($a).rows
            if {![winfo exists $rows]} { return -1 }
            switch -- $service {
                59 {
                    set index [$rows size]
                    $rows insert end $text
                    return $index
                }
                60 {
                    $rows delete 0 end
                    return 0
                }
                61 {
                    set selected [$rows curselection]
                    if {$selected eq {}} { return -2 }
                    return [lindex $selected 0]
                }
                62 {
                    if {$b >= [$rows size]} { return -1 }
                    $rows selection clear 0 end
                    $rows selection set $b
                    $rows activate $b
                    $rows see $b
                    return 0
                }
                63 {
                    if {$b >= [$rows size]} { return -1 }
                    return [yc::text_points [$rows get $b] $c]
                }
                123 {
                    if {$b == 0} {
                        bind $rows <Return> {}
                        bind $rows <Double-Button-1> {}
                    } else {
                        set window [string range [winfo toplevel $rows] 2 end]
                        bind $rows <Return> [list yc::activate_row $rows $window $b]
                        bind $rows <Double-Button-1> [list yc::activate_row $rows $window $b %y]
                    }
                    return 0
                }
            }
        }
    }
    return -1
}
