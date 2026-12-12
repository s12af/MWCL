
git config --global user.name "s12af"
git config --global user.email "362561880+s12af@users.noreply.github.com"

git remote remove origin

git remote add origin https://github.com/s12af/MWCL.git

git add .

git commit -m "Initial commit: MC Launcher source code, GPL‑v3"

git branch -M main

git push -u origin main