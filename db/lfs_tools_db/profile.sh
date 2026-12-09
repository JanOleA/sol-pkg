# The lfs user's environment, from LFS chapter 4 ("Setting Up the Environment",
# its ~/.bashrc), sourced at the start of every step of lfs_tools_db. LFS comes
# from the lfs_dir setting. Chapter 7's steps in the chroot don't use it.
set +h
umask 022
: "${LFS:?lfs_dir is not set}"
LC_ALL=POSIX
LFS_TGT=$(uname -m)-lfs-linux-gnu
PATH=/usr/bin
if [ ! -L /bin ]; then PATH=/bin:$PATH; fi
PATH=$LFS/tools/bin:$PATH
CONFIG_SITE=$LFS/usr/share/config.site
export LFS LC_ALL LFS_TGT PATH CONFIG_SITE
