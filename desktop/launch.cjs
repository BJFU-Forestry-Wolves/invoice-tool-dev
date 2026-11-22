const {spawn}=require('node:child_process');
const electron=require('electron');
const env={...process.env};
delete env.ELECTRON_RUN_AS_NODE;
const child=spawn(electron,['.'],{stdio:'inherit',env,windowsHide:true});
child.on('exit',code=>process.exit(code??1));
