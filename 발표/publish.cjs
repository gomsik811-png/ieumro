// Publish a committed presentation without switching branches or touching the working index.
const {execFileSync}=require('node:child_process');
const {mkdtempSync,rmSync,rmdirSync}=require('node:fs');
const path=require('node:path');
const cwd=path.resolve(__dirname,'..');
const git=(...args)=>execFileSync('git',args,{cwd,encoding:'utf8'}).trim();
const fail=msg=>{throw new Error(msg)};
const source='발표/public/index.html', dest='presentation/index.html';
const url='https://gomsik811-png.github.io/ieumro/presentation/';
if(git('branch','--show-current')!=='presentation')fail('presentation 브랜치에서 실행하세요.');
for(const args of [['origin'],['--push','origin']]){
  if(!/^(?:https:\/\/github\.com\/|git@github\.com:)gomsik811-png\/ieumro(?:\.git)?$/i.test(git('remote','get-url','--all',...args)))
    fail('origin이 팀 저장소와 일치하지 않습니다.');
}
if(git('status','--porcelain'))fail('변경 내용을 확인하고 먼저 커밋하세요.');
git('fetch','--no-tags','origin','refs/heads/main:refs/remotes/origin/main','refs/heads/presentation:refs/remotes/origin/presentation');
const revision=git('rev-parse','HEAD'), main=git('rev-parse','origin/main');
if(revision!==git('rev-parse','origin/presentation'))fail('원격 presentation과 로컬 브랜치를 먼저 동기화하세요.');
const blob=git('rev-parse',revision+':'+source);
const previous=git('ls-tree',main,'--',dest).split(/\s+/)[2];
if(previous===blob){console.log('이미 배포한 발표입니다.',url);process.exit(0)}
if(previous){
  const known=git('rev-list','--objects',revision,'--',source).split('\n').some(row=>row.startsWith(previous+' '));
  if(!known)fail('main의 발표 파일이 따로 수정되었습니다. 변경 내역을 확인하세요.');
}
const temp=mkdtempSync(path.join(git('rev-parse','--absolute-git-dir'),'publish-'));
try{
  process.env.GIT_INDEX_FILE=path.join(temp,'index');
  git('read-tree',main);
  git('update-index','--add','--cacheinfo','100644',blob,dest);
  const tree=git('write-tree');
  if(git('diff','--name-only',main,tree)!==dest)fail('공개 경로 외 파일이 변경되었습니다.');
  const commit=git('commit-tree',tree,'-p',main,'-m','발표 자료 배포 ('+revision.slice(0,10)+')');
  if(process.argv.includes('--check'))console.log('배포 대상 확인 완료',dest);
  else {
    git('push','origin',commit+':refs/heads/main');
    console.log('GitHub Pages 배포 요청 완료',url);
  }
} finally {
  rmSync(path.join(temp,'index'),{force:true});
  rmdirSync(temp);
}
