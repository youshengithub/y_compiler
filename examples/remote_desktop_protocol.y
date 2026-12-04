#ifndef __REMOTE_DESKTOP_PROTOCOL_Y__
#define __REMOTE_DESKTOP_PROTOCOL_Y__

#include "remote_admin_protocol.y"
#include <desktop.y>
#include <checksum.y>

#define DESK_STATUS 40
#define DESK_CONNECT 41
#define DESK_CONFIRM 14
#define DESK_UNCHANGED 15
#define DESK_FRAME 1
#define DESK_INPUT 2
#define DESK_APPROVAL_TIME 45000
#define DESK_FRAME_TIME 10000
#define DESK_CHUNK 2048

int valid_desktop_image(int image[3]){
    return image[0]>0 && image[0]<=DESKTOP_WIDTH && image[1]>0 && image[1]<=DESKTOP_HEIGHT &&
           image[2]==image[0]*image[1]*4;
}

#endif
