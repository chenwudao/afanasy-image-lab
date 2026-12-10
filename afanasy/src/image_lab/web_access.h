#pragma once
#include <string>

namespace image_lab {
// The first line of stdin is a JSON request. Only admission has a binary body.
// Credentials never appear in process arguments or event logs.
int webRequest(const std::string &operation);
}
