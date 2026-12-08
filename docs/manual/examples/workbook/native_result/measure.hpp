
#include <expected>
#include <climits>

namespace measure {
inline std::expected<int, int> divide(int total, int count) {
    if (count == 0 || (total == INT_MIN && count == -1)) {
        return std::unexpected(8);
    }
    return total / count;
}
}
