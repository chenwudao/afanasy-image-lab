#pragma once
// Compatibility include for the render adapter.
#include "../image_lab/dispatch_policy.h"

namespace image_schedule {
inline std::string policy() {
    std::string value;
    if (const char *root = std::getenv("IMAGE_LAB_ROOT")) {
        std::ifstream file(std::string(root)+"/scheduler-mode");
        if ((file >> value) && valid(value)) return value;
    }
    const char *initial = std::getenv("IMAGE_LAB_SCHEDULER");
    return initial ? initial : "priority";
}

}
