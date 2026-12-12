set nocompatible number laststatus=2 nowrap noswapfile
set statusline=FILE:\ %f\ \ \ line\ %l/%L
highlight Redact term=NONE cterm=NONE ctermfg=0 ctermbg=0
autocmd VimEnter * call matchadd('Redact', '^\(shared_network_id\|admin_cidr\|ssh_public_key\)\s*=\s*"\zs[^"]*')
autocmd VimEnter * normal! G
