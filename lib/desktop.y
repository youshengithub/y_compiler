#ifndef __DESKTOP_Y__
#define __DESKTOP_Y__

#define DESKTOP_OPEN 1
#define DESKTOP_POLL 2
#define DESKTOP_HOST_STATE 3
#define DESKTOP_CAPTURE 4
#define DESKTOP_READ 5
#define DESKTOP_BEGIN_IMAGE 6
#define DESKTOP_WRITE 7
#define DESKTOP_PRESENT 8
#define DESKTOP_INPUT 9
#define DESKTOP_CLOSE 10
#define DESKTOP_PERMISSION 11
#define DESKTOP_FRAME_TIMING 12
#define DESKTOP_APPEND_CAPTURE 13
#define DESKTOP_WRITE_BUFFER 14
#define DESKTOP_WAIT 15

#define DESKTOP_HOST 1
#define DESKTOP_VIEWER 2
#define DESKTOP_LOCAL_ALLOW 10
#define DESKTOP_LOCAL_STOP 11
#define DESKTOP_MOUSE_MOVE 1
#define DESKTOP_MOUSE_DOWN 2
#define DESKTOP_MOUSE_UP 3
#define DESKTOP_TEXT 4
#define DESKTOP_KEY 5
#define DESKTOP_CLOSED -2
#define DESKTOP_WIDTH 640
#define DESKTOP_HEIGHT 360
#define DESKTOP_MAX_IMAGE 921600

int desktop_call(int operation,int offset,int data[2048],int count){
    asm("HOST desktop_call\n");
    return EAX;
}

int desktop_buffer_call(int operation,int offset,int handle,int count){
    asm("HOST desktop_call\n");
    return EAX;
}

#endif
