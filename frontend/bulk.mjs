// Bounded client-side orchestration: the existing server admission boundary
// owns authorization, quotas, idempotency and atomic per-file screening jobs.
export const BINARY_TYPES=Object.freeze({pdf:'application/pdf',docx:'application/vnd.openxmlformats-officedocument.wordprocessingml.document',xlsx:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',pptx:'application/vnd.openxmlformats-officedocument.presentationml.presentation',html:'text/html',htm:'text/html',eml:'message/rfc822',vtt:'text/vtt',srt:'application/x-subrip',json:'application/json'});
const TEXT_TYPES=Object.freeze({txt:'text/plain',md:'text/markdown'});
export const MAX_BATCH_FILES=20;
export const MAX_BATCH_BYTES=10*1024*1024;

export class UploadBatch {
  constructor(files,{binaryEnabled=false,keyFactory=()=>crypto.randomUUID()}={}){
    const selected=Array.from(files);
    if(!selected.length||selected.length>MAX_BATCH_FILES)throw new Error('Select between 1 and 20 files.');
    if(selected.some(f=>!Number.isSafeInteger(f.size)||f.size<0)||selected.reduce((sum,f)=>sum+f.size,0)>MAX_BATCH_BYTES)throw new Error('The batch exceeds 10 MiB.');
    this.running=false;
    this.rows=selected.map(file=>{
      const ext=String(file.name).split('.').pop().toLowerCase(),isText=Object.hasOwn(TEXT_TYPES,ext),isBinary=binaryEnabled&&Object.hasOwn(BINARY_TYPES,ext);
      const valid=(isText||isBinary)&&file.size>0&&file.size<=(isText?65536:1048576)&&file.name.trim().length>0&&file.name.length<=200;
      return {file,name:file.name,size:file.size,type:isText?TEXT_TYPES[ext]:isBinary?BINARY_TYPES[ext]:null,binary:isBinary,key:keyFactory(),status:valid?'pending':'invalid',detail:valid?'Awaiting submission':'Unsupported format, size or file name'};
    });
  }
  async submit(service,{authorized=false,shouldContinue=()=>true,onProgress=()=>{}}={}){
    if(authorized!==true)throw new Error('Confirm authorization for all selected documents.');
    if(this.running)throw new Error('Upload batch already running.');
    this.running=true;
    try{
      for(const row of this.rows){
        if(!shouldContinue())break;
        if(!['pending','failed'].includes(row.status))continue;
        row.status='submitting';row.detail='Sending to quarantine';onProgress();
        try{
          const bytes=new Uint8Array(await row.file.arrayBuffer());
          if(bytes.length!==row.size)throw new Error('File changed');
          if(!shouldContinue()){row.status='pending';row.detail='Paused before submission';break;}
          const body={title:row.name,media_type:row.type,request_key:row.key,authorized:true};
          let result;
          if(row.binary){result=await service.binaryUploadMultipart(body,bytes);}
          else {const content=new TextDecoder('utf-8',{fatal:true,ignoreBOM:true}).decode(bytes);result=await service.upload({...body,content});}
          if(!result?.upload_id||!['quarantined','released'].includes(result.status))throw new Error('Unexpected response');
          row.status='submitted';row.detail=result.status;row.uploadId=result.upload_id;
        }catch{row.status='failed';row.detail='Submission not confirmed; retry with the same key';}
        onProgress();
      }
    }finally{this.running=false;onProgress();}
  }
}
