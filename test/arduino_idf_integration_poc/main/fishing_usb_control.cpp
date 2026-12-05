#include "fishing_web_server.h"

#include <array>
#include <cstring>
#include "freertos/FreeRTOS.h"
#include "freertos/portmacro.h"

namespace {
using Report = std::array<uint8_t, 15>;
using paxg::web::CommandType;

portMUX_TYPE reportLock = portMUX_INITIALIZER_UNLOCKED;
Report request{};
Report response{};
bool busy = false;

uint32_t commandId = 0;
uint32_t submittedAt = 0;

void finish(uint8_t result) {
    const auto status = paxg::web::getPublishedStatusSnapshot();
    portENTER_CRITICAL(&reportLock);
    response = request;
    response[4] = result;
    response[5] = status.armed;
    response[6] = static_cast<uint8_t>(status.fsmState);
    response[7] = static_cast<uint8_t>(status.stopReason);
    response[8] = status.bagFull;
    response[9] = static_cast<uint8_t>(status.keyState);
    busy = false;
    portEXIT_CRITICAL(&reportLock);
}
}

extern "C" void fishing_usb_get_report(uint8_t* buffer) {
    portENTER_CRITICAL(&reportLock);
    std::memcpy(buffer, response.data(), response.size());
    portEXIT_CRITICAL(&reportLock);
}

extern "C" void fishing_usb_set_report(const uint8_t* buffer) {
    portENTER_CRITICAL(&reportLock);
    if (!busy && std::memcmp(response.data(), buffer, 4) != 0) {
        std::memcpy(request.data(), buffer, request.size());
        busy = true;
    }
    portEXIT_CRITICAL(&reportLock);
}

// Runs after processing the shared command queue and publishing its status.
void serviceFishingUsb(uint32_t now) {
    if (commandId) {
        paxg::web::CommandOutcome outcome;
        if (paxg::web::getCommandOutcome(commandId, &outcome)) {
            commandId = 0;
            finish(outcome.success ? 1 : 2);
        } else if (now - submittedAt >= 500) {
            commandId = 0;
            finish(3);
        }
        return;
    }

    portENTER_CRITICAL(&reportLock);
    const bool pending = busy;
    const uint8_t opcode = request[4];
    portEXIT_CRITICAL(&reportLock);
    if (!pending) return;

    CommandType command;
    switch (opcode) {
        case 0: finish(1); return;
        case 1: command = CommandType::Arm; break;
        case 2: command = CommandType::Start; break;
        case 3: command = CommandType::Stop; break;
        case 4: command = CommandType::ResetBagFull; break;
        default: finish(2); return;
    }

    if (paxg::web::enqueueCommand(command, &commandId)) {
        submittedAt = now;
    } else {
        finish(2);
    }
}
