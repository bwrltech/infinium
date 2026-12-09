#include "Edition.hpp"

#include "libslic3r/libslic3r.h"
#include "libslic3r/Utils.hpp"

#include <boost/filesystem.hpp>
#include <cctype>
#include <boost/log/trivial.hpp>
#include <boost/nowide/fstream.hpp>
#include <nlohmann/json.hpp>

namespace Slic3r {
namespace GUI {

static std::vector<std::string> string_list(const nlohmann::json& j, const char* key)
{
    std::vector<std::string> out;
    if (j.contains(key) && j[key].is_array())
        for (const auto& v : j[key])
            if (v.is_string())
                out.emplace_back(v.get<std::string>());
    return out;
}

static Edition load_edition()
{
    Edition e;
    if (resources_dir().empty())
        return e;
    const boost::filesystem::path file = boost::filesystem::path(resources_dir()) / "edition.json";
    if (!boost::filesystem::exists(file))
        return e;
    try {
        boost::nowide::ifstream in(file.string());
        const nlohmann::json    j = nlohmann::json::parse(in);
        e.key          = j.value("key", std::string());
        e.name         = j.value("name", std::string());
        e.vendor       = j.value("vendor", std::string());
        e.model        = j.value("model", std::string());
        e.nozzle       = j.value("nozzle", std::string());
        e.printer_link = j.value("printer_link", std::string());
        e.nozzles      = string_list(j, "nozzles");
        e.filaments    = string_list(j, "filaments");
        // The key becomes a folder name: letters, digits, - and _ only.
        bool key_ok = !e.key.empty();
        for (char c : e.key)
            key_ok = key_ok && (std::isalnum(static_cast<unsigned char>(c)) || c == '-' || c == '_');
        e.active = key_ok && !e.name.empty();
        if (!e.active)
            BOOST_LOG_TRIVIAL(error) << "edition.json needs a \"key\" (letters, digits, - and _) and a \"name\"; ignored";
        else
            BOOST_LOG_TRIVIAL(info) << "Edition: " << e.name << " (settings folder " << e.key << ")";
    } catch (const std::exception& ex) {
        BOOST_LOG_TRIVIAL(error) << "edition.json could not be read: " << ex.what();
        e = Edition();
    }
    return e;
}

const Edition& edition()
{
    static const Edition e = load_edition();
    return e;
}

std::string Edition::full_name() const
{
    return active ? name : std::string(SLIC3R_APP_FULL_NAME);
}

} // namespace GUI
} // namespace Slic3r
