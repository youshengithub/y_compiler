#ifndef __GUI_Y__
#define __GUI_Y__

#define GUI_NONE 0
#define GUI_ERROR -1
#define GUI_CLOSED -2
#define GUI_VERTICAL 0
#define GUI_HORIZONTAL 1
#define GUI_HORIZONTAL_FILL 3
#define GUI_OPEN_FILE 0
#define GUI_SAVE_FILE 1

int gui_open(int title[256], int length, int width, int height){
    asm("HOST gui_open\n");
    return EAX;
}

int gui_add(int window, int kind, int event_id, int text[256], int length){
    asm("HOST gui_add\n");
    return EAX;
}

int gui_poll(int window){
    asm("HOST gui_poll\n");
    return EAX;
}

int gui_wait(int window){
    asm("HOST gui_wait\n");
    return EAX;
}

int gui_close(int window){
    asm("HOST gui_close\n");
    return EAX;
}

int gui_set_text(int control, int value[256], int length){
    asm("HOST gui_set_text\n");
    return EAX;
}

int gui_remove(int control){
    asm("HOST gui_remove\n");
    return EAX;
}

int gui_invoke(int control){
    asm("HOST gui_invoke\n");
    return EAX;
}

int gui_read_text(int control, int buffer[256], int capacity){
    asm("HOST gui_read_text\n");
    return EAX;
}

int gui_get_checked(int control){
    asm("HOST gui_get_checked\n");
    return EAX;
}

int gui_set_checked(int control, int selected){
    asm("HOST gui_set_checked\n");
    return EAX;
}

int gui_list_append(int control, int text[1024], int length){
    asm("HOST gui_list_append\n");
    return EAX;
}

int gui_list_clear(int control){
    asm("HOST gui_list_clear\n");
    return EAX;
}

int gui_list_selected(int control){
    asm("HOST gui_list_selected\n");
    return EAX;
}

int gui_list_select(int control, int index){
    asm("HOST gui_list_select\n");
    return EAX;
}

int gui_list_read(int control, int index, int buffer[1024], int capacity){
    asm("HOST gui_list_read\n");
    return EAX;
}

int gui_list_on_activate(int control,int event){
    asm("HOST gui_list_on_activate\n");
    return EAX;
}

int gui_set_progress(int control, int value, int maximum){
    asm("HOST gui_set_progress\n");
    return EAX;
}

int gui_wait_for(int window, int milliseconds){
    asm("HOST gui_wait_for\n");
    return EAX;
}

int gui_focus(int control){
    asm("HOST gui_focus\n");
    return EAX;
}

int gui_set_enabled(int control, int enabled){
    asm("HOST gui_set_enabled\n");
    return EAX;
}

int gui_pick_file(int window,int mode,int suggested[256],int length,int output[1024],int capacity){
    asm("HOST gui_pick_file\n");
    return EAX;
}

int gui_load_image(int control,int path[1024],int length){
    asm("HOST gui_load_image\n");
    return EAX;
}

class Window{
    int handle;

    void init(){
        handle=0;
    }

    int open(int title[256], int length, int width, int height){
        if(handle>0){return GUI_ERROR;}
        handle=gui_open(title,length,width,height);
        if(handle<=0){return GUI_ERROR;}
        return 0;
    }

    int id(){
        return handle;
    }

    int poll(){
        if(handle<=0){return GUI_ERROR;}
        return gui_poll(handle);
    }

    int wait(){
        if(handle<=0){return GUI_ERROR;}
        return gui_wait(handle);
    }

    // Return GUI_NONE on timeout. Zero processes already-pending events.
    int wait_for(int milliseconds){
        if(handle<=0){return GUI_ERROR;}
        return gui_wait_for(handle,milliseconds);
    }

    // Return a path length, 0 on cancel, or an error. On cancel keep output untouched.
    int pick_file(int mode,int suggested[256],int length,int output[1024],int capacity){
        return gui_pick_file(handle,mode,suggested,length,output,capacity);
    }

    int close(){
        if(handle<=0){return GUI_ERROR;}
        int status;status=gui_close(handle);
        handle=0;
        return status;
    }
};

class Label{
    int handle;

    void init(){
        handle=0;
    }

    int attach(int window, int text[256], int length){
        if(handle>0){return GUI_ERROR;}
        handle=gui_add(window,1,0,text,length);
        if(handle<=0){return GUI_ERROR;}
        return 0;
    }

    int set_text(int text[256], int length){
        return gui_set_text(handle,text,length);
    }

    int close(){
        int status;status=gui_remove(handle);
        handle=0;
        return status;
    }
};

class Button{
    int handle;

    void init(){
        handle=0;
    }

    int attach(int window, int text[256], int length, int event_id){
        if(handle>0){return GUI_ERROR;}
        handle=gui_add(window,2,event_id,text,length);
        if(handle<=0){return GUI_ERROR;}
        return 0;
    }

    int set_text(int text[256], int length){
        return gui_set_text(handle,text,length);
    }

    int invoke(){
        return gui_invoke(handle);
    }

    int set_enabled(int enabled){
        return gui_set_enabled(handle,enabled);
    }

    int close(){
        int status;status=gui_remove(handle);
        handle=0;
        return status;
    }
};

class TextField{
    int handle;

    void init(){
        handle=0;
    }

    int attach(int window, int text[256], int length, int submit_event){
        if(handle>0){return GUI_ERROR;}
        handle=gui_add(window,3,submit_event,text,length);
        if(handle<=0){return GUI_ERROR;}
        return 0;
    }

    int set_text(int text[256], int length){
        return gui_set_text(handle,text,length);
    }

    // Return the number of code points. A small buffer is left unchanged.
    int read(int buffer[256], int capacity){
        return gui_read_text(handle,buffer,capacity);
    }

    // Select this field when the window receives keyboard focus.
    int focus(){
        return gui_focus(handle);
    }

    int set_enabled(int enabled){
        return gui_set_enabled(handle,enabled);
    }

    int close(){
        int status;status=gui_remove(handle);
        handle=0;
        return status;
    }
};

class CheckBox{
    int handle;

    void init(){
        handle=0;
    }

    int attach(int window, int text[256], int length, int change_event){
        if(handle>0){return GUI_ERROR;}
        handle=gui_add(window,4,change_event,text,length);
        if(handle<=0){return GUI_ERROR;}
        return 0;
    }

    int set_text(int text[256], int length){
        return gui_set_text(handle,text,length);
    }

    int checked(){
        return gui_get_checked(handle);
    }

    int set_checked(int selected){
        return gui_set_checked(handle,selected);
    }

    int toggle(){
        return gui_invoke(handle);
    }

    int set_enabled(int enabled){
        return gui_set_enabled(handle,enabled);
    }

    int close(){
        int status;status=gui_remove(handle);
        handle=0;
        return status;
    }
};

class ListBox{
    int handle;

    void init(){
        handle=0;
    }

    int attach(int window, int selection_event){
        if(handle>0){return GUI_ERROR;}
        int empty[1];
        handle=gui_add(window,5,selection_event,empty,0);
        if(handle<=0){return GUI_ERROR;}
        return 0;
    }

    int on_activate(int event){
        return gui_list_on_activate(handle,event);
    }

    // Return the new row's zero-based index.
    int append(int text[1024], int length){
        return gui_list_append(handle,text,length);
    }

    int clear(){
        return gui_list_clear(handle);
    }

    // Return -2 if no row is selected, or -1 if the control is unavailable.
    int selected(){
        return gui_list_selected(handle);
    }

    int select(int index){
        return gui_list_select(handle,index);
    }

    // Return -2 for a short buffer, keeping the destination unchanged.
    int read(int index, int buffer[1024], int capacity){
        return gui_list_read(handle,index,buffer,capacity);
    }

    int close(){
        int status;status=gui_remove(handle);
        handle=0;
        return status;
    }
};
class Panel{
    int handle;

    void init(){
        handle=0;
    }

    int attach(int parent, int direction){
        if(handle>0 || (direction!=GUI_VERTICAL && direction!=GUI_HORIZONTAL &&
                        direction!=GUI_HORIZONTAL_FILL)){return GUI_ERROR;}
        int empty[1];
        handle=gui_add(parent,7,direction,empty,0);
        if(handle<=0){handle=0;return GUI_ERROR;}
        return 0;
    }

    int id(){
        return handle;
    }

    int close(){
        int status;status=gui_remove(handle);
        handle=0;
        return status;
    }
};

class ImageView{
    int handle;

    void init(){handle=0;}

    int attach(int window){
        if(handle>0){return GUI_ERROR;}
        int empty[1];
        handle=gui_add(window,8,0,empty,0);
        if(handle<=0){return GUI_ERROR;}
        return 0;
    }

    // Display a bounded thumbnail of a local PNG or GIF. A failed load keeps the previous image.
    int load(int path[1024],int length){return gui_load_image(handle,path,length);}

    int clear(){int empty[1];return this.load(empty,0);}

    int close(){
        int status;status=gui_remove(handle);
        handle=0;
        return status;
    }
};

class ProgressBar{
    int handle;
    int current;
    int limit;

    void init(){
        handle=0;
        current=0;
        limit=0;
    }

    int attach(int window, int maximum){
        if(handle>0 || maximum<1 || maximum>2147483647){return GUI_ERROR;}
        int empty[1];
        handle=gui_add(window,6,0,empty,0);
        if(handle<=0){handle=0;return GUI_ERROR;}
        if(this.set_range(0,maximum)!=0){gui_remove(handle);this.init();return GUI_ERROR;}
        return 0;
    }

    int set_range(int value, int maximum){
        if(gui_set_progress(handle,value,maximum)!=0){return GUI_ERROR;}
        current=value;
        limit=maximum;
        return 0;
    }

    int set(int value){
        return this.set_range(value,limit);
    }

    int advance(int delta){
        if(delta<0 || delta>limit-current){return GUI_ERROR;}
        return this.set(current+delta);
    }

    int value(){
        return current;
    }

    int maximum(){
        return limit;
    }

    int close(){
        int status;status=gui_remove(handle);
        this.init();
        return status;
    }
};

#endif
