#include "remote_admin_client_core.y"
#include "remote_admin_profiles.y"
#include <gui.y>
#include <stdio.y>
#include <text_builder.y>
#include <thread.y>
#include <utc_time.y>

#define ADMIN_GUI_CHOOSE_KEY 21
#define ADMIN_GUI_UP 22
#define ADMIN_GUI_ENTER 23
#define ADMIN_GUI_OPEN_NOTES 24
#define ADMIN_GUI_CANCEL_TRANSFER 25
#define ADMIN_GUI_PROFILE 26
#define ADMIN_GUI_USE_PROFILE 27
#define ADMIN_GUI_ACTIVATE_FILE 28
#define ADMIN_GUI_BAD_KEY -10

class AdminWindow{
    Window window;
    TextField port_field;
    TextField key_field;
    ListBox files;
    Label details;
    Label folder_caption;
    Label notice;
    ImageView preview;
    ProgressBar progress;
    ProgressBar transfer_bar;
    AtomicInt transfer_expected;
    AtomicInt transfer_progress;
    AtomicInt transfer_cancel;
    Thread worker;
    IntChannel replies;
    AdminClient client;
    Window audit_window;
    ListBox audit_rows;
    Window notes_window;
    ListBox notes_rows;
    TextField note_field;
    Button refresh_notes_button;
    Button send_note_button;
    Window text_window;
    ListBox text_rows;
    Window profile_window;
    ListBox profile_rows;
    Button use_profile_button;

    Button refresh_button;
    Button health_button;
    Button choose_key_button;
    Button diagnostics_button;
    Button audit_button;
    Button notes_button;
    Button profile_button;
    Button up_button;
    Button enter_button;
    Button info_button;
    Button check_button;
    Button text_button;
    Button get_button;
    Button put_button;
    Button cancel_transfer_button;
    Button job_start_button;
    Button job_status_button;
    Button job_cancel_button;

    int active;
    int port;
    int key[1024];int key_length;
    int folder[769];int folder_length;
    int name[769];int name_length;
    int path[1024];int path_length;
    int rows;
    int note[241];int note_length;int refresh_notes;
    int profile_path[1024];int profile_length;
    int poll_job;int next_poll;

    int connect_controls(int id){
        Panel connection;connection.init();
        Label port_label;port_label.init();
        Label key_label;key_label.init();
        int port_text[32]="本机端口 (127.0.0.1)";
        int key_text[16]="密钥文件";
        int health_text[16]="服务状态";
        int key_button_text[16]="选择密钥";
        int refresh_text[16]="刷新列表";
        int diagnostics_text[16]="运行指标";
        int audit_text[16]="操作记录";
        int notes_text[16]="值班消息";
        int profile_text[16]="连接配置";
        int defaults[8]="49031";int port_value[6];int length;
        length=read_arg(0,port_value,6);
        if(length<0){strcpy(port_value,defaults,6);length=5;}
        if(connection.attach(id,GUI_HORIZONTAL)!=0){return -1;}
        int bar;bar=connection.id();
        if(port_label.attach(bar,port_text,strlen(port_text,32))!=0 ||
           port_field.attach(bar,port_value,length,ADMIN_TREE)!=0 ||
           refresh_button.attach(bar,refresh_text,4,ADMIN_TREE)!=0 ||
           health_button.attach(bar,health_text,4,ADMIN_HEALTH)!=0 ||
           diagnostics_button.attach(bar,diagnostics_text,4,ADMIN_DIAGNOSTICS)!=0 ||
           audit_button.attach(bar,audit_text,4,ADMIN_AUDIT)!=0 ||
           notes_button.attach(bar,notes_text,4,ADMIN_GUI_OPEN_NOTES)!=0 ||
           profile_button.attach(bar,profile_text,4,ADMIN_GUI_PROFILE)!=0 ||
           choose_key_button.attach(bar,key_button_text,4,ADMIN_GUI_CHOOSE_KEY)!=0 ||
           key_label.attach(id,key_text,4)!=0){return -1;}
        key_length=read_arg(1,key,1024);
        if(key_length<0){int fallback[16]="admin.key";strcpy(key,fallback,16);key_length=9;}
        return key_field.attach(id,key,key_length,ADMIN_TREE);
    }

    int workspace_controls(int id){
        Panel body;body.init();
        Panel left;left.init();
        Panel right;right.init();
        Panel file_actions;file_actions.init();
        Panel navigation;navigation.init();
        Panel job_actions;job_actions.init();
        Label thumbnail;thumbnail.init();
        int left_title[16]="共享目录 /";
        int right_title[16]="图像预览";
        int empty[1];
        if(body.attach(id,GUI_HORIZONTAL_FILL)!=0 || left.attach(body.id(),GUI_VERTICAL)!=0 ||
           right.attach(body.id(),GUI_VERTICAL)!=0){return -1;}
        if(folder_caption.attach(left.id(),left_title,strlen(left_title,16))!=0 ||
           navigation.attach(left.id(),GUI_HORIZONTAL)!=0 || files.attach(left.id(),0)!=0 ||
           files.on_activate(ADMIN_GUI_ACTIVATE_FILE)!=0 ||
           transfer_bar.attach(left.id(),1)!=0 ||
           file_actions.attach(left.id(),GUI_HORIZONTAL)!=0 ||
           thumbnail.attach(right.id(),right_title,4)!=0 || preview.attach(right.id())!=0 ||
           details.attach(right.id(),empty,0)!=0 || progress.attach(right.id(),1)!=0 ||
           job_actions.attach(right.id(),GUI_HORIZONTAL)!=0){return -1;}
        int frow;int jrow;
        frow=file_actions.id();jrow=job_actions.id();
        int info_text[16]="文件详情";int check_text[16]="校验 CRC32";
        int get_text[16]="下载文件";int put_text[16]="上传文件";
        int text_preview[16]="文本预览";
        int job_start_text[16]="后台校验";int job_status_text[16]="任务进度";int job_cancel_text[16]="取消任务";
        int up_text[16]="上一级";int enter_text[16]="打开文件夹";
        int cancel_transfer_text[16]="取消传输";
        if(up_button.attach(navigation.id(),up_text,3,ADMIN_GUI_UP)!=0 ||
           enter_button.attach(navigation.id(),enter_text,5,ADMIN_GUI_ENTER)!=0 ||
           cancel_transfer_button.attach(navigation.id(),cancel_transfer_text,4,ADMIN_GUI_CANCEL_TRANSFER)!=0 ||
           info_button.attach(frow,info_text,4,ADMIN_INFO)!=0 ||
           check_button.attach(frow,check_text,strlen(check_text,16),ADMIN_CHECK)!=0 ||
           text_button.attach(frow,text_preview,4,ADMIN_TEXT_PREVIEW)!=0 ||
           get_button.attach(frow,get_text,4,ADMIN_GET)!=0 || put_button.attach(frow,put_text,4,ADMIN_PUT)!=0 ||
           job_start_button.attach(jrow,job_start_text,4,ADMIN_JOB_START)!=0 ||
           job_status_button.attach(jrow,job_status_text,4,ADMIN_JOB_STATUS)!=0 ||
           job_cancel_button.attach(jrow,job_cancel_text,4,ADMIN_JOB_CANCEL)!=0){return -1;}
        return 0;
    }

    int open(){
        window.init();worker.init();
        port_field.init();key_field.init();files.init();details.init();folder_caption.init();notice.init();
        preview.init();progress.init();transfer_bar.init();
        audit_window.init();audit_rows.init();
        notes_window.init();notes_rows.init();note_field.init();
        text_window.init();text_rows.init();
        profile_window.init();profile_rows.init();use_profile_button.init();
        refresh_button.init();health_button.init();choose_key_button.init();info_button.init();
        diagnostics_button.init();audit_button.init();notes_button.init();profile_button.init();
        up_button.init();enter_button.init();
        refresh_notes_button.init();send_note_button.init();
        check_button.init();get_button.init();put_button.init();text_button.init();
        cancel_transfer_button.init();
        job_start_button.init();job_status_button.init();job_cancel_button.init();
        active=0;poll_job=0;refresh_notes=0;folder_length=0;folder[0]=0;
        int title[32]="Y 远程管理 · 运维工作台";
        int ready[32]="刷新列表后选择文件";
        if(transfer_expected.init(0)!=0 || transfer_progress.init(0)!=0 || transfer_cancel.init(0)!=0 ||
           window.open(title,strlen(title,32),1040,600)!=0 ||
           this.connect_controls(window.id())!=0 || this.workspace_controls(window.id())!=0 ||
           notice.attach(window.id(),ready,strlen(ready,32))!=0){return -1;}
        cancel_transfer_button.set_enabled(0);
        return 0;
    }

    void show(int message[96]){notice.set_text(message,strlen(message,96));}

    void enable(int status){
        refresh_button.set_enabled(status);health_button.set_enabled(status);choose_key_button.set_enabled(status);
        diagnostics_button.set_enabled(status);audit_button.set_enabled(status);notes_button.set_enabled(status);
        profile_button.set_enabled(status);
        up_button.set_enabled(status);enter_button.set_enabled(status);
        info_button.set_enabled(status);check_button.set_enabled(status);get_button.set_enabled(status);
        text_button.set_enabled(status);
        put_button.set_enabled(status);job_start_button.set_enabled(status);
        job_status_button.set_enabled(status);job_cancel_button.set_enabled(status);
        if(notes_window.id()>0){refresh_notes_button.set_enabled(status);send_note_button.set_enabled(status);}
    }

    int join_folder(int destination[],const int basename[],int length){
        StringBuilder relative;relative.init();
        if(folder_length>0){relative.append(folder,folder_length);relative.append_char(47);}
        relative.append(basename,length);
        int count;count=relative.copy_to(destination,769);
        if(admin_valid_relative(destination,count,0)!=1){return -1;}
        return count;
    }

    void show_folder(){
        StringBuilder label;label.init();
        int prefix[24]="共享目录 /";
        label.append(prefix,strlen(prefix,24));label.append(folder,folder_length);
        int text[800];int count;count=label.copy_to(text,800);
        if(count>=0){folder_caption.set_text(text,count);}
    }

    void navigate(int entry,int event){
        if(event==ADMIN_GUI_UP){
            if(folder_length==0){return;}
            while(folder_length>0 && folder[folder_length-1]!=47){folder_length--;}
            if(folder_length>0){folder_length--;}
            folder[folder_length]=0;
        }else{
            int child[257];int length;
            length=files.read(files.selected(),child,257);
            if(length<2 || child[length-1]!=47){int choose[32]="请选择要打开的文件夹";this.show(choose);return;}
            int relative[769];int count;
            count=this.join_folder(relative,child,length-1);
            if(count<1){int limit[32]="目录深度或路径长度达到上限";this.show(limit);return;}
            array_move(folder,relative,count+1);folder_length=count;
        }
        this.show_folder();this.begin(entry,ADMIN_TREE);
    }

    void open_selection(int entry){
        int selected[257];int length;
        length=files.read(files.selected(),selected,257);
        if(length<1){return;}
        if(selected[length-1]==47){this.navigate(entry,ADMIN_GUI_ENTER);}
        else{this.begin(entry,ADMIN_INFO);}
    }

    int prepare_audit(){
        if(audit_window.id()>0){
            if(audit_window.poll()!=GUI_CLOSED){return audit_rows.clear();}
            audit_window.close();
        }
        audit_rows.init();
        int title[24]="Y 运维操作记录";
        if(audit_window.open(title,strlen(title,24),710,390)!=0){return -1;}
        return audit_rows.attach(audit_window.id(),0);
    }

    int prepare_text(){
        if(text_window.id()>0){
            if(text_window.poll()!=GUI_CLOSED){return text_rows.clear();}
            text_window.close();
        }
        text_rows.init();
        int title[24]="Y 共享文本预览";
        if(text_window.open(title,strlen(title,24),720,380)!=0){return -1;}
        return text_rows.attach(text_window.id(),0);
    }

    int prepare_notes(){
        if(notes_window.id()>0){
            if(notes_window.poll()!=GUI_CLOSED){return 0;}
            notes_window.close();
        }
        notes_rows.init();note_field.init();refresh_notes_button.init();send_note_button.init();
        Panel actions;actions.init();Label caption;caption.init();
        int title[24]="Y 运维值班消息";
        int hint[32]="发送给已连接到同一服务端的操作者";
        int refresh[16]="刷新消息";int send[16]="发送消息";int empty[1];
        if(notes_window.open(title,strlen(title,24),700,430)!=0){return -1;}
        int id;id=notes_window.id();
        if(notes_rows.attach(id,0)!=0 || caption.attach(id,hint,strlen(hint,32))!=0 ||
           note_field.attach(id,empty,0,ADMIN_NOTE_POST)!=0 || actions.attach(id,GUI_HORIZONTAL)!=0 ||
           refresh_notes_button.attach(actions.id(),refresh,4,ADMIN_NOTE_LIST)!=0 ||
           send_note_button.attach(actions.id(),send,4,ADMIN_NOTE_POST)!=0){return -1;}
        return 0;
    }

    void choose_key(){
        int empty[1];int selected[1024];int length;
        length=window.pick_file(GUI_OPEN_FILE,empty,0,selected,1024);
        if(length>0){key_field.set_text(selected,length);}
    }

    void load_profiles(){
        int empty[1];int selected[1024];int length;
        length=window.pick_file(GUI_OPEN_FILE,empty,0,selected,1024);
        if(length<=0){return;}
        AdminProfiles book;
        if(book.open(selected,length)!=0){int unavailable[32]="无法打开连接配置";this.show(unavailable);return;}
        if(profile_window.id()>0){profile_window.close();}
        profile_rows.init();use_profile_button.init();
        int title[32]="选择远程连接配置";int use[16]="使用所选连接";
        if(profile_window.open(title,strlen(title,32),480,340)!=0 ||
           profile_rows.attach(profile_window.id(),0)!=0 ||
           use_profile_button.attach(profile_window.id(),use,strlen(use,16),ADMIN_GUI_USE_PROFILE)!=0){
            book.close();return;
        }
        int status;int found;found=0;
        status=book.next();
        while(status==1){profile_rows.append(book.label,book.label_length);found++;status=book.next();}
        if(book.close()!=0 || status<0 || found==0){
            profile_window.close();
            int invalid[40]="连接配置为空或格式有误";this.show(invalid);return;
        }
        array_move(profile_path,selected,length+1);profile_length=length;
        profile_rows.select(0);
    }

    void use_profile(int entry){
        int caption[81];int length;int endpoint[1];int secret_file[1024];int size[1];
        length=profile_rows.read(profile_rows.selected(),caption,81);
        if(admin_find_profile(profile_path,profile_length,caption,length,endpoint,secret_file,size)!=0){
            int invalid[48]="连接配置找不到该名称，或名称重复";this.show(invalid);return;
        }
        int digits[6];int count;count=int_to_str_checked(endpoint[0],digits,6);
        if(count<1 || port_field.set_text(digits,count)!=0 || key_field.set_text(secret_file,size[0])!=0){return;}
        profile_window.close();
        if(audit_window.id()>0){audit_window.close();}
        if(notes_window.id()>0){notes_window.close();}
        if(text_window.id()>0){text_window.close();}
        poll_job=0;refresh_notes=0;folder_length=0;folder[0]=0;
        preview.clear();details.set_text(caption,length);
        progress.set_range(0,1);transfer_bar.set_range(0,1);
        this.show_folder();this.begin(entry,ADMIN_TREE);
    }

    void begin(int entry,int action){
        int digits[6];int length;
        length=port_field.read(digits,6);port=admin_parse_port(digits,length);
        if(port<=0){int invalid[32]="请输入 1 到 65535 的端口";this.show(invalid);return;}
        key_length=key_field.read(key,1024);
        if(key_length<1){int missing[32]="请选择密钥文件";this.show(missing);return;}
        name_length=0;
        int basename[257];int basename_length;basename_length=0;
        if(action==ADMIN_TREE){
            array_move(name,folder,folder_length+1);name_length=folder_length;
        }else if(admin_named_action(action)==1){
            basename_length=files.read(files.selected(),basename,257);
            if(basename_length<1 || basename[basename_length-1]==47){
                int select[32]="请先从共享列表选择一个文件";this.show(select);return;
            }
            name_length=this.join_folder(name,basename,basename_length);
            if(name_length<1){int bad_name[32]="所选文件路径超出范围";this.show(bad_name);return;}
        }
        if(action==ADMIN_GET || action==ADMIN_PUT){
            if(action==ADMIN_GET){path_length=window.pick_file(GUI_SAVE_FILE,basename,basename_length,path,1024);}
            else{int empty[1];path_length=window.pick_file(GUI_OPEN_FILE,empty,0,path,1024);}
            if(path_length==0){return;}
            if(path_length<0){int bad_path[32]="无法读取所选择的路径";this.show(bad_path);return;}
            transfer_expected.store(0);transfer_progress.store(0);transfer_cancel.store(0);
            transfer_bar.set_range(0,1);
        }
        if(action==ADMIN_AUDIT && this.prepare_audit()!=0){int failed[32]="无法打开操作记录";this.show(failed);return;}
        if(action==ADMIN_NOTE_POST){
            note_length=note_field.read(note,241);
            if(note_length<1 || admin_safe_text(note,note_length,0)!=1){
                int bad_note[48]="消息需要 1 到 240 个可显示字符";this.show(bad_note);return;
            }
        }
        if(replies.init(256)!=0){int failed[32]="无法建立后台请求";this.show(failed);return;}
        if(worker.start(entry,action)!=0){
            replies.close();
            int failed[32]="无法启动后台请求";this.show(failed);return;
        }
        active=action;
        rows=0;
        if(action==ADMIN_TREE){files.clear();}
        this.enable(0);
        if(action==ADMIN_GET || action==ADMIN_PUT){cancel_transfer_button.set_enabled(1);}
        if(action!=ADMIN_JOB_STATUS || poll_job==0){int pending[32]="正在处理请求…";this.show(pending);}
    }

    int publish(int value[255],int count){
        int record[256];record[0]=count;
        if(count<1 || count>255 || array_move(&record[1],value,count)!=count){return -1;}
        if(channel_send_record(replies.id(),record,count+1)!=1){return -1;}
        return ADMIN_OK;
    }

    int request(int action){
        if(admin_load_token_file(key,key_length,client.token)!=0){return ADMIN_GUI_BAD_KEY;}
        if(action==ADMIN_GET || action==ADMIN_PUT){
            client.transfer.observe(transfer_expected.id(),transfer_progress.id(),transfer_cancel.id());
        }
        int status;int result[256];
        if(action==ADMIN_NOTE_POST){
            status=client.post_note(port,note,note_length,result);
            client.close();
            if(status!=ADMIN_OK){return status;}
            return this.publish(result,2);
        }
        if(action==ADMIN_PUT){
            status=client.upload(port,path,path_length,result);
            client.close();
            if(status!=ADMIN_OK){return status;}
            return this.publish(result,strlen(result,256));
        }
        status=client.begin(port,action,name,name_length);
        if(status==ADMIN_OK){status=this.read_response(action,result);}
        client.close();
        return status;
    }

    int read_response(int action,int data[256]){
        if(action==ADMIN_GET){return client.transfer.receive_file(path,path_length);}
        if(action==ADMIN_TREE){
            int length;int kind[1];length=client.transfer.session.read_entry(data,kind);
            while(length>0){
                // The sign marks folders without consuming a channel cell for the type.
                if(kind[0]==PATH_DIRECTORY){data[0]=0-data[0];}
                if(this.publish(data,length)!=ADMIN_OK){return -1;}
                length=client.transfer.session.read_entry(data,kind);
            }
            if(length==0){return ADMIN_OK;}
            if(length== -2){return ADMIN_TRUNCATED;}
            return ADMIN_BAD_TRANSFER;
        }
        if(action==ADMIN_AUDIT){
            if(client.transfer.session.read_values(data,1)!=0 || data[0]<0 || data[0]>32){return ADMIN_BAD_TRANSFER;}
            int count;int i;count=data[0];
            for(i=0;i<count;i++){
                if(client.transfer.session.read_values(data,5)!=0 || this.publish(data,5)!=ADMIN_OK){return ADMIN_BAD_TRANSFER;}
            }
            return ADMIN_OK;
        }
        if(action==ADMIN_NOTE_LIST){
            if(client.transfer.session.read_values(data,1)!=0 || data[0]<0 || data[0]>ADMIN_NOTES_LIMIT){return ADMIN_BAD_TRANSFER;}
            int count;int i;int length;int message[241];count=data[0];
            for(i=0;i<count;i++){
                if(client.transfer.session.read_values(data,2)!=0){return ADMIN_BAD_TRANSFER;}
                length=client.transfer.session.read_text(message,0);
                if(length<1 || array_move(&data[2],message,length)!=length ||
                   this.publish(data,length+2)!=ADMIN_OK){return ADMIN_BAD_TRANSFER;}
            }
            return ADMIN_OK;
        }
        if(action==ADMIN_TEXT_PREVIEW){
            if(client.transfer.session.read_values(data,1)!=0 || (data[0]!=0 && data[0]!=1)){return ADMIN_BAD_TRANSFER;}
            int text[241];int length;length=client.transfer.session.read_text(text,1);
            if(length<0 || array_move(&data[1],text,length)!=length){return ADMIN_BAD_TRANSFER;}
            return this.publish(data,length+1);
        }
        if(action==ADMIN_CHECK){
            if(client.read_number(action,data)!=ADMIN_OK){return ADMIN_BAD_TRANSFER;}
            return this.publish(data,1);
        }
        int count;count=5;
        if(action==ADMIN_INFO){count=2;}
        if(action==ADMIN_HEALTH || action==ADMIN_DIAGNOSTICS){count=6;}
        if(client.transfer.session.read_values(data,count)!=0){return ADMIN_BAD_TRANSFER;}
        return this.publish(data,count);
    }

    void show_number(int prefix[],int value,int suffix[]){
        StringBuilder text;text.init();
        text.append(prefix,strlen(prefix,len(prefix)));text.append_int(value);text.append(suffix,strlen(suffix,len(suffix)));
        int message[96];
        if(text.copy_to(message,96)>=0){this.show(message);}
    }

    void render_job(int values[5]){
        int state;int done;int total;
        state=values[1];done=values[2];total=values[3];
        if(total>=0 && total<=ADMIN_MAX_BYTES && done>=0 && done<=total){
            int limit;limit=total;
            if(limit==0){limit=1;}
            progress.set_range(done,limit);
        }
        int running[32]="校验已处理 ";int bytes[32]=" 字节";
        int finished[32]="校验已完成，CRC32 ";int empty[1];empty[0]=0;
        poll_job=0;
        if(state==1 || state==5){poll_job=1;next_poll=monotonic_millis()+800;}
        if(state==0){int idle[32]="暂无后台任务";this.show(idle);}
        if(state==1){this.show_number(running,done,bytes);}
        if(state==2){this.show_number(finished,values[4],empty);}
        if(state==3){int cancelled[32]="校验已取消";this.show(cancelled);}
        if(state==4){int failed[32]="校验失败";this.show(failed);}
        if(state==5){int pending[32]="正在取消校验…";this.show(pending);}
    }

    void render(int values[],int count){
        if(active==ADMIN_TREE){
            if(values[0]<0){
                values[0]=0-values[0];
                int item[256];array_move(item,values,count);item[count]=47;
                files.append(item,count+1);
            }else{files.append(values,count);}
            rows++;return;
        }
        int empty[1];empty[0]=0;
        if(active==ADMIN_CHECK && count==1){int text[16]="CRC32 ";this.show_number(text,values[0],empty);return;}
        if(active==ADMIN_NOTE_POST && count==2){
            int posted[32]="已发送值班消息 #";this.show_number(posted,values[0],empty);return;
        }
        if(active==ADMIN_NOTE_LIST && count>2){
            if(rows==0){notes_rows.clear();}
            StringBuilder record;record.init();
            UtcDateTime stamp;int time[25];
            record.append_char(35);record.append_int(values[0]);record.append_char(32);
            if(stamp.from_millis(values[1])==0 && stamp.format(time,25)==24){record.append(time,24);record.append_char(32);}
            record.append(values[2:count],count-2);
            int item[300];int length;length=record.copy_to(item,300);
            if(length>=0){notes_rows.append(item,length);rows++;}
            return;
        }
        if(active==ADMIN_TEXT_PREVIEW && count>=1){
            if(this.prepare_text()!=0){int failed[32]="无法打开文本预览";this.show(failed);return;}
            int start;int end;start=1;
            for(end=1;end<count;end++){
                if(values[end]==10){text_rows.append(&values[start],end-start);start=end+1;}
            }
            if(start<count){text_rows.append(&values[start],count-start);}
            if(count==1){int blank[16]="空文件";text_rows.append(blank,3);}
            if(values[0]==1){int limit[32]="预览已达到 240 字符上限";this.show(limit);}
            else{int ready[32]="已读取文本预览";this.show(ready);}
            return;
        }
        if(active==ADMIN_INFO && count==2){
            StringBuilder info;info.init();
            int size[24]="大小 ";int date[32]=" 字节，修改于 ";
            info.append(size,strlen(size,24));info.append_int(values[0]);
            info.append(date,strlen(date,32));
            UtcDateTime modified;int formatted[25];
            if(modified.from_millis(values[1])==0 && modified.format(formatted,25)==24){info.append(formatted,24);}
            else{info.append_int(values[1]);}
            int message[96];int length;length=info.copy_to(message,96);
            if(length>=0){details.set_text(message,length);}
            int updated[32]="已读取文件详情";this.show(updated);return;
        }
        if(active==ADMIN_HEALTH && count==6){
            StringBuilder health;health.init();
            int pid[24]="服务端 PID ";int uptime[24]="，运行 ";int seconds[16]=" 秒";
            int inbox_on[24]="，收件箱已启用";int inbox_off[24]="，收件箱未启用";
            health.append(pid,strlen(pid,24));health.append_int(values[0]);
            health.append(uptime,strlen(uptime,24));health.append_int(values[2]/1000);
            health.append(seconds,strlen(seconds,16));
            if(values[4]==1){health.append(inbox_on,strlen(inbox_on,24));}
            else{health.append(inbox_off,strlen(inbox_off,24));}
            int message[96];if(health.copy_to(message,96)>=0){this.show(message);}
            return;
        }
        if(active==ADMIN_DIAGNOSTICS && count==6){
            StringBuilder counters;counters.init();
            int total[24]="请求 ";int failure[24]=" 次，失败 ";int suffix[12]=" 次";
            int sent[24]="，下载 ";int received[24]=" B，上传 ";int unit[8]=" B";
            counters.append(total,strlen(total,24));counters.append_int(values[0]);
            counters.append(failure,strlen(failure,24));counters.append_int(values[2]);
            counters.append(suffix,strlen(suffix,12));counters.append(sent,strlen(sent,24));
            counters.append_int(values[3]);counters.append(received,strlen(received,24));
            counters.append_int(values[4]);counters.append(unit,strlen(unit,8));
            int message[160];int length;length=counters.copy_to(message,160);
            if(length>=0){notice.set_text(message,length);}
            return;
        }
        if(active==ADMIN_AUDIT && count==5){
            StringBuilder record;record.init();
            UtcDateTime time;int stamp[25];
            int operation[12]="  操作 ";int status[12]="  结果 ";int bytes[16]="  字节 ";
            if(time.from_millis(values[0])==0 && time.format(stamp,25)==24){record.append(stamp,24);}
            record.append(operation,strlen(operation,12));record.append_int(values[1]);
            record.append(status,strlen(status,12));record.append_int(values[2]);
            record.append(bytes,strlen(bytes,16));record.append_int(values[3]);
            int row[160];int length;length=record.copy_to(row,160);
            if(length>=0){audit_rows.append(row,length);rows++;}
            return;
        }
        if(active==ADMIN_PUT){
            StringBuilder receipt;receipt.init();
            int prefix[32]="上传完成，收件编号 ";
            receipt.append(prefix,strlen(prefix,32));receipt.append(values,count);
            int message[96];if(receipt.copy_to(message,96)>=0){this.show(message);}
            return;
        }
        if(count==5){this.render_job(values);}
    }

    void drain(){
        int data[255];int count[1];
        while(channel_receive_record(replies.id(),data,255,count)==1){this.render(data,count[0]);}
    }

    void finish(int status){
        if(status==ADMIN_GUI_BAD_KEY){int invalid[32]="密钥文件必须可读且正好 32 字节";this.show(invalid);}
        else if(status==ADMIN_TRUNCATED && active==ADMIN_TREE){int truncated[48]="已显示前 256 项，列表达到上限";this.show(truncated);}
        else if(status==ADMIN_CANCELLED){int cancelled[32]="传输已取消";this.show(cancelled);}
        else if(status!=ADMIN_OK){int error[96];admin_error_text(status,error);this.show(error);}
        else if(active==ADMIN_TREE){int empty[1];empty[0]=0;int suffix[32]=" 项共享内容";this.show_number(empty,rows,suffix);}
        else if(active==ADMIN_AUDIT){int empty[1];empty[0]=0;int suffix[32]=" 条操作记录";this.show_number(empty,rows,suffix);}
        else if(active==ADMIN_NOTE_LIST){
            if(rows==0){notes_rows.clear();}
            int empty[1];empty[0]=0;int suffix[32]=" 条值班消息";this.show_number(empty,rows,suffix);
        }
        else if(active==ADMIN_NOTE_POST){int empty[1];note_field.set_text(empty,0);refresh_notes=1;}
        else if(active==ADMIN_GET){
            if(preview.load(path,path_length)==0){int image[32]="图像已下载并预览";this.show(image);}
            else{int saved[32]="文件已下载并通过校验";this.show(saved);}
        }
        if(status!=ADMIN_OK && active==ADMIN_JOB_STATUS){poll_job=0;}
        replies.seal();replies.close();
        active=0;
        cancel_transfer_button.set_enabled(0);
        this.enable(1);
    }

    void show_transfer(){
        int expected[1];int done[1];
        if(transfer_expected.load(expected)!=0 || transfer_progress.load(done)!=0 ||
           expected[0]<1 || expected[0]>ADMIN_MAX_BYTES || done[0]<0 || done[0]>expected[0]){return;}
        if(transfer_bar.maximum()!=expected[0] || transfer_bar.value()!=done[0]){
            transfer_bar.set_range(done[0],expected[0]);
        }
    }

    int serve_events(int entry){
        int event;int result[1];int joined;int notes_event;int profile_event;
        event=0;
        if(args_count()>=2){this.begin(entry,ADMIN_TREE);}
        while(event>=0){
            if(active!=0 || poll_job==1 || notes_window.id()>0 || profile_window.id()>0){event=window.wait_for(35);}
            else{event=window.wait();}
            if(event<0){break;}
            if(notes_window.id()>0){
                notes_event=notes_window.poll();
                if(notes_event==GUI_CLOSED){notes_window.close();}
                else if(event==0 && active==0){event=notes_event;}
            }
            if(profile_window.id()>0){
                profile_event=profile_window.poll();
                if(profile_event==GUI_CLOSED){profile_window.close();}
                else if(event==0 && active==0){event=profile_event;}
            }
            if(active!=0){
                if(active==ADMIN_GET || active==ADMIN_PUT){
                    if(event==ADMIN_GUI_CANCEL_TRANSFER){
                        transfer_cancel.store(1);cancel_transfer_button.set_enabled(0);
                        int cancelling[32]="正在取消传输…";this.show(cancelling);
                    }
                    this.show_transfer();
                }
                this.drain();
                joined=worker.try_join(result);
                if(joined==0){this.drain();this.finish(result[0]);}
                if(joined<0){this.finish(-1);}
            }else{
                if(event==ADMIN_GUI_CHOOSE_KEY){this.choose_key();}
                if(event==ADMIN_GUI_PROFILE){this.load_profiles();}
                if(event==ADMIN_GUI_USE_PROFILE){this.use_profile(entry);}
                if(event==ADMIN_GUI_UP || event==ADMIN_GUI_ENTER){this.navigate(entry,event);}
                if(event==ADMIN_GUI_ACTIVATE_FILE){this.open_selection(entry);}
                if(event==ADMIN_GUI_OPEN_NOTES && this.prepare_notes()==0){this.begin(entry,ADMIN_NOTE_LIST);}
                if(event>=ADMIN_INFO && event<=ADMIN_TEXT_PREVIEW){this.begin(entry,event);}
                if(event==0 && refresh_notes==1){
                    refresh_notes=0;
                    if(notes_window.id()>0){this.begin(entry,ADMIN_NOTE_LIST);}
                }
                if(event==0 && poll_job==1 && monotonic_millis()>=next_poll){this.begin(entry,ADMIN_JOB_STATUS);}
            }
        }
        if(active!=0){
            if(active==ADMIN_GET || active==ADMIN_PUT){transfer_cancel.store(1);}
            replies.seal();worker.join(result);replies.close();
        }
        if(audit_window.id()>0){audit_window.close();}
        if(notes_window.id()>0){notes_window.close();}
        if(text_window.id()>0){text_window.close();}
        if(profile_window.id()>0){profile_window.close();}
        transfer_cancel.close();transfer_progress.close();transfer_expected.close();
        if(event==GUI_CLOSED){return 0;}
        return -1;
    }
};

AdminWindow app;
int admin_gui_request(int action){return app.request(action);}
if(app.open()!=0 || app.serve_events(&admin_gui_request)!=0){
    int error[96]="无法打开 Y 远程管理窗口。请检查当前桌面会话和窗口后端。";
    print_error(error,strlen(error,96));print_error_char(10);exit_process(1);
}
