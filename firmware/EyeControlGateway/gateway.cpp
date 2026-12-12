#include "gateway.h"
#include "sensor_config.h"

#include <Arduino.h>
#include <WiFi.h>
#include <cJSON.h>
#include <cstring>
#include <driver/gpio.h>
#include <esp_now.h>
#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>
#include <memory>

namespace {
constexpr gpio_num_t kLedPin = GPIO_NUM_26;
constexpr size_t kMaxPayload = 256;
constexpr size_t kCommandCacheCapacity = 64;
constexpr int kReplySpace = 128;
constexpr uint32_t kSensorTimeoutMs = 5000;
constexpr char kLdrPrefix[] = "Light Value: ";

struct CommandResult {
  char id[33] = {};
  bool requestedOn = false;
  bool on = false;
  bool success = false;
};

struct SensorReading {
  uint32_t receivedAt;
  uint16_t ldr;
};

CommandResult commandCache[kCommandCacheCapacity];
size_t nextCacheEntry = 0;
bool lightOn = false;
bool gatewayReady = false;
char serialLine[kMaxPayload + 2];
size_t serialLength = 0;
bool discardingLine = false;

StaticQueue_t sensorQueueControl;
alignas(SensorReading) uint8_t sensorQueueStorage[sizeof(SensorReading)];
QueueHandle_t sensorQueue = nullptr;
bool sensorAvailable = false;
uint32_t lastReadingAt = 0;

const char *jsonBool(bool value) {
  return value ? "true" : "false";
}

void sendError(const char *id, const char *code) {
  if (id != nullptr) {
    Serial.printf("{\"type\":\"ERROR\",\"command_id\":\"%s\",\"code\":\"%s\"}\n", id, code);
  } else {
    Serial.printf("{\"type\":\"ERROR\",\"command_id\":null,\"code\":\"%s\"}\n", code);
  }
}

void sendAck(const CommandResult &result) {
  Serial.printf("{\"type\":\"ACK\",\"command_id\":\"%s\",\"device\":\"LIGHT\","
                "\"on\":%s,\"success\":%s}\n",
                result.id, jsonBool(result.on), jsonBool(result.success));
}

void sendSensorStatus(bool available) {
  Serial.printf("{\"type\":\"SENSOR_STATUS\",\"sensor\":\"LDR\",\"available\":%s}\n",
                jsonBool(available));
}

bool isCommandId(const char *id) {
  if (id == nullptr || std::strlen(id) != 32) {
    return false;
  }
  for (size_t i = 0; i < 32; ++i) {
    char c = id[i];
    if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) {
      return false;
    }
  }
  return true;
}

bool validUtf8(const uint8_t *bytes, size_t length) {
  for (size_t i = 0; i < length;) {
    uint8_t first = bytes[i++];
    if (first < 0x80) {
      continue;
    }
    if (first < 0xc2 || first > 0xf4) {
      return false;
    }
    size_t tails = first < 0xe0 ? 1 : (first < 0xf0 ? 2 : 3);
    if (tails > length - i) {
      return false;
    }
    uint8_t second = bytes[i];
    if ((first == 0xe0 && second < 0xa0) || (first == 0xed && second > 0x9f)
        || (first == 0xf0 && second < 0x90) || (first == 0xf4 && second > 0x8f)) {
      return false;
    }
    while (tails-- > 0) {
      if ((bytes[i++] & 0xc0) != 0x80) {
        return false;
      }
    }
  }
  return true;
}

bool validJsonText(const char *line, size_t length) {
  const auto *bytes = reinterpret_cast<const uint8_t *>(line);
  if (!validUtf8(bytes, length) ||
      (length >= 3 && bytes[0] == 0xef && bytes[1] == 0xbb && bytes[2] == 0xbf)) {
    return false;
  }
  bool quoted = false;
  for (size_t i = 0; i < length; ++i) {
    uint8_t c = bytes[i];
    if (quoted && c == '\\') {
      // cJSON exposes C strings. Embedded NULs would truncate field values.
      if (++i == length || bytes[i] < 0x20 ||
          (i + 4 < length && std::memcmp(line + i, "u0000", 5) == 0)) {
        return false;
      }
    } else if (c == '"') {
      quoted = !quoted;
    } else if (c < 0x20 && (quoted || (c != '\t' && c != '\r' && c != '\n'))) {
      return false;
    }
  }
  return !quoted;
}

int uniqueFieldCount(const cJSON *object) {
  int count = 0;
  for (const cJSON *item = object->child; item != nullptr; item = item->next) {
    for (const cJSON *previous = object->child; previous != item; previous = previous->next) {
      if (std::strcmp(previous->string, item->string) == 0) {
        return -1;
      }
    }
    ++count;
  }
  return count;
}

void applyCommand(const char *id, bool requestedOn) {
  for (const auto &result : commandCache) {
    if (std::strcmp(result.id, id) == 0) {
      if (result.requestedOn == requestedOn) {
        sendAck(result);
      } else {
        sendError(id, "COMMAND_ID_CONFLICT");
      }
      return;
    }
  }
  bool success = gpio_set_level(kLedPin, requestedOn ? 1 : 0) == ESP_OK;
  if (success) {
    lightOn = requestedOn;
  }
  auto &result = commandCache[nextCacheEntry];
  std::memcpy(result.id, id, sizeof(result.id));
  result.requestedOn = requestedOn;
  result.on = lightOn;
  result.success = success;
  nextCacheEntry = (nextCacheEntry + 1) % kCommandCacheCapacity;
  sendAck(result);
}

void handleLine(char *line, size_t length) {
  if (!validJsonText(line, length)) {
    sendError(nullptr, "INVALID_JSON");
    return;
  }
  std::unique_ptr<cJSON, decltype(&cJSON_Delete)> root(
      cJSON_ParseWithLengthOpts(line, length + 1, nullptr, true), cJSON_Delete);
  if (!cJSON_IsObject(root.get())) {
    sendError(nullptr, "INVALID_JSON");
    return;
  }
  int fields = uniqueFieldCount(root.get());
  if (fields < 0) {
    sendError(nullptr, "INVALID_JSON");
    return;
  }

  const auto *type = cJSON_GetObjectItemCaseSensitive(root.get(), "type");
  const auto *idField = cJSON_GetObjectItemCaseSensitive(root.get(), "command_id");
  const char *id = cJSON_GetStringValue(idField);
  bool goodId = isCommandId(id);
  if (type == nullptr) {
    sendError(goodId ? id : nullptr, "MISSING_FIELD");
    return;
  }
  if (!cJSON_IsString(type)) {
    sendError(goodId ? id : nullptr, "INVALID_FIELD_TYPE");
    return;
  }
  if (std::strcmp(type->valuestring, "GET_STATE") == 0) {
    if (fields == 1) {
      Serial.printf("{\"type\":\"STATE\",\"light\":%s}\n", jsonBool(lightOn));
    } else {
      sendError(nullptr, "INVALID_FIELD_TYPE");
    }
    return;
  }
  if (std::strcmp(type->valuestring, "CMD") != 0) {
    sendError(goodId ? id : nullptr, "UNSUPPORTED_TYPE");
    return;
  }
  const auto *action = cJSON_GetObjectItemCaseSensitive(root.get(), "action");
  if (idField == nullptr || action == nullptr) {
    sendError(goodId ? id : nullptr, "MISSING_FIELD");
  } else if (!cJSON_IsString(idField) || !cJSON_IsString(action) || fields != 3) {
    sendError(goodId ? id : nullptr, "INVALID_FIELD_TYPE");
  } else if (!goodId) {
    sendError(nullptr, "INVALID_COMMAND_ID");
  } else if (std::strcmp(action->valuestring, "LIGHT_ON") == 0) {
    applyCommand(id, true);
  } else if (std::strcmp(action->valuestring, "LIGHT_OFF") == 0) {
    applyCommand(id, false);
  } else {
    sendError(id, "UNSUPPORTED_ACTION");
  }
}

void serviceSerial() {
  for (size_t remaining = 512;
       remaining > 0 && Serial.available() > 0 && Serial.availableForWrite() >= kReplySpace;
       --remaining) {
    int value = Serial.read();
    if (value < 0) {
      return;
    }
    if (value == '\n') {
      if (!discardingLine) {
        if (serialLength > 0 && serialLine[serialLength - 1] == '\r') {
          --serialLength;
        }
        serialLine[serialLength] = '\0';
        handleLine(serialLine, serialLength);
      }
      serialLength = 0;
      discardingLine = false;
    } else if (!discardingLine) {
      if (serialLength > kMaxPayload || (serialLength == kMaxPayload && value != '\r')) {
        discardingLine = true;
        sendError(nullptr, "MESSAGE_TOO_LONG");
      } else {
        serialLine[serialLength++] = static_cast<char>(value);
      }
    }
  }
}

void onSensorReceive(const esp_now_recv_info_t *info, const uint8_t *data, int length) {
  if (!kSensorNodeMacVerified || info == nullptr || info->src_addr == nullptr
      || std::memcmp(info->src_addr, kSensorNodeMac, sizeof(kSensorNodeMac)) != 0
      || data == nullptr || length <= 0) {
    return;
  }
  if (data[length - 1] == '\0') {
    --length;
  }
  constexpr int prefixLength = sizeof(kLdrPrefix) - 1;
  if (length <= prefixLength || length > prefixLength + 4
      || std::memcmp(data, kLdrPrefix, prefixLength) != 0) {
    return;
  }
  unsigned int ldr = 0;
  for (int i = prefixLength; i < length; ++i) {
    if (data[i] < '0' || data[i] > '9') {
      return;
    }
    ldr = ldr * 10 + (data[i] - '0');
  }
  if (ldr <= 4095) {
    SensorReading reading{millis(), static_cast<uint16_t>(ldr)};
    xQueueOverwrite(sensorQueue, &reading);
  }
}

void serviceSensor() {
  if (Serial.availableForWrite() < kReplySpace) {
    return;
  }
  SensorReading reading;
  if (xQueueReceive(sensorQueue, &reading, 0) == pdTRUE &&
      millis() - reading.receivedAt < kSensorTimeoutMs) {
    lastReadingAt = reading.receivedAt;
    if (!sensorAvailable) {
      sensorAvailable = true;
      sendSensorStatus(true);
    }
    Serial.printf("{\"type\":\"SENSOR\",\"ldr\":%u}\n", static_cast<unsigned int>(reading.ldr));
  } else if (sensorAvailable && millis() - lastReadingAt >= kSensorTimeoutMs) {
    sensorAvailable = false;
    sendSensorStatus(false);
  }
}
}  // namespace

void startGateway() {
  if (gpio_set_level(kLedPin, 0) != ESP_OK ||
      gpio_set_direction(kLedPin, GPIO_MODE_OUTPUT) != ESP_OK) {
    return;
  }
  Serial.setRxBufferSize(1024);
  Serial.setTxBufferSize(1024);
  Serial.begin(115200, SERIAL_8N1);

  sensorQueue = xQueueCreateStatic(1, sizeof(SensorReading), sensorQueueStorage, &sensorQueueControl);
  if (WiFi.mode(WIFI_STA) && esp_now_init() == ESP_OK) {
    esp_now_register_recv_cb(onSensorReceive);
  }

  gatewayReady = true;
  Serial.println("{\"type\":\"READY\",\"version\":1}");
  sendSensorStatus(false);
}

void pollGateway() {
  if (gatewayReady) {
    serviceSerial();
    serviceSensor();
  }
}
