#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <mutex>
#include <optional>
#include <string>
#include <thread>
#include <utility>

namespace yc_example {
namespace {

struct Summary {
    std::string text;
    std::int64_t line_breaks;
};

using Completion = void (*)(Summary, void *);

void summarize(std::string text, Completion complete, void *context) {
    auto line_breaks = std::count(text.begin(), text.end(), '\n');
    complete({std::move(text), line_breaks}, context);
}

class PendingAnalysis {
    std::mutex mutex_;
    std::optional<Summary> result_;
    std::thread worker_;

    static void publish(Summary summary, void *context) {
        auto &job = *static_cast<PendingAnalysis *>(context);
        std::lock_guard<std::mutex> lock(job.mutex_);
        job.result_.emplace(std::move(summary));
    }

public:
    explicit PendingAnalysis(std::string text)
        : worker_([this, text = std::move(text)]() mutable {
              summarize(std::move(text), publish, this);
          }) {}

    ~PendingAnalysis() {
        worker_.join();
    }

    std::int32_t poll(std::int64_t *metadata, std::size_t fields,
                      std::int64_t *text, std::size_t capacity) {
        std::lock_guard<std::mutex> lock(mutex_);
        if (!result_) return 0;
        const auto &summary = *result_;
        if (fields < 2 || capacity < summary.text.size()) return -2;
        for (std::size_t i = 0; i < summary.text.size(); ++i) {
            text[i] = static_cast<unsigned char>(summary.text[i]);
        }
        metadata[0] = static_cast<std::int64_t>(summary.text.size());
        metadata[1] = summary.line_breaks;
        result_.reset();
        return 1;
    }
};

}  // namespace

void *start_analysis(const std::int64_t *bytes, std::size_t count) {
    std::string text;
    text.reserve(count);
    for (std::size_t i = 0; i < count; ++i) {
        if (bytes[i] < 0 || bytes[i] > 255) return nullptr;
        text.push_back(static_cast<char>(static_cast<unsigned char>(bytes[i])));
    }
    return new PendingAnalysis(std::move(text));
}

std::int32_t poll_analysis(void *handle, std::int64_t *metadata, std::size_t fields,
                           std::int64_t *text, std::size_t capacity) {
    if (!handle) return -1;
    return static_cast<PendingAnalysis *>(handle)->poll(metadata, fields, text, capacity);
}

void close_analysis(void *handle) {
    delete static_cast<PendingAnalysis *>(handle);
}

}  // namespace yc_example
