# Builds rhap-mdd-patch, the Linux command-line front end of the Rhapsody MDD
# patches, natively. The patch logic comes from rhapsody-patcher-common, kept in
# common/ (a git submodule) and reached by Meson through the symbolic link
# subprojects/common -> ../common.
#
#   meson setup build
#   meson compile -C build
#
# Apple's original BootX header is not built in unless asked for with
# -Dcommon:bootx_source=<image or device> or BOOTX_SOURCE (see common/README.md);
# a binary built that way must not be published.
project('rhapsody-patcher-mdd-linux', 'c',
  version : '0.10',
  meson_version : '>= 1.1.0',
  default_options : [
    'buildtype=plain',
    'optimization=2',
    'debug=false',
    'warning_level=1',     # -Wall
  ],
)

if not import('fs').is_file('common/meson.build')
  error('common/ is empty: run "git submodule update --init" first.')
endif

add_project_arguments('-Wno-pointer-sign', language : 'c')

common = subproject('common')
patchcore_dep = common.get_variable('patchcore_dep')

executable('rhap-mdd-patch', 'src/rhap-mdd-patch.c',
  dependencies : patchcore_dep,
  c_args : ['-D_FILE_OFFSET_BITS=64'],
  install : true,
)
