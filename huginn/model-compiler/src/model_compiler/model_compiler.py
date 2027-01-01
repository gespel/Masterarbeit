import json
from jinja2 import Template

FRAC_BITS = 15
Q_SCALE = 1 << FRAC_BITS
Q_MIN, Q_MAX = -(1 << 15), (1 << 15) - 1


class ModelCompiler:
    def __init__(self, model_function_prefix: str, neon_enabled: bool = False, data_type: str = "int16_t") -> None:
        self.model_function_prefix = model_function_prefix
        self.neon_enabled = neon_enabled
        self.data_type = data_type
        self.layer_function = f"""static void {self.model_function_prefix}layer(const {data_type} *in, const {data_type} *w, const {data_type} *b, {data_type} *out, int rows, int cols, int relu) {{
    for (int r = 0; r < rows; r++) {{
        int64_t acc = 0;
        for (int c = 0; c < cols; c++)
            acc += (int32_t)w[r * cols + c] * (int32_t)in[c];
        acc >>= {self.model_function_prefix}NN_SHIFT;
        acc += b[r];
        if (relu && acc < 0)
            acc = 0;
        if (acc > INT16_MAX)
            acc = INT16_MAX;
        if (acc < INT16_MIN)
            acc = INT16_MIN;
        out[r] = ({data_type})acc;
    }}
}}
"""
        self.neon_layer_function = f"""static void {self.model_function_prefix}layer(const {data_type} *in, const {data_type} *w, const {data_type} *b, {data_type} *out, int rows, int cols, int relu) {{
    for (int r = 0; r < rows; r++) {{
        const {data_type} *wr = w + r * cols;
        int64x2_t vacc = vdupq_n_s64(0);
        int c = 0;
        for (int i = 0; c + 8 <= cols; c += 8) {{
            int16x8_t wv = vld1q_s16(wr + c);
            int16x8_t iv = vld1q_s16(in + c);
            vacc = vpadalq_s32(vacc, vmull_s16(vget_low_s16(wv), vget_low_s16(iv)));
            vacc = vpadalq_s32(vacc, vmull_high_s16(wv, iv));
        }}
        int64_t acc = vaddvq_s64(vacc);
        for (int i = 0; c < cols; c++) {{
            acc += (int32_t)wr[c] * (int32_t)in[c];
        }}
        acc >>= {self.model_function_prefix}NN_SHIFT;
        acc += b[r];
        if (relu && acc < 0)
            acc = 0;
        if (acc > INT16_MAX)
            acc = INT16_MAX;
        if (acc < INT16_MIN)
            acc = INT16_MIN;
        out[r] = ({data_type})acc;
    }}
}}
"""

    def compile_mlp(self, model_json: dict) -> str:
        out = ""
        defines = f"#include <stdint.h>{"\n#include <arm_neon.h>" if self.neon_enabled else ""}\n\n#define {self.model_function_prefix}NN_SHIFT {FRAC_BITS}\n"
        weight_defs = ""
        bias_defs = ""
        values_defs = ""

        #print("Compiling the model...")
        i = 0
        weights = model_json["model_def"]["weights"]
        for layer_weights in weights:
            # check if the parameter is a weight or bias

            #print(f"Layer: {name}, Weight shape: {weight.shape}")
            defines += f"#define {self.model_function_prefix}NN_H{i} {model_json["model_def"]["layers"][i][0]}\n"

            weight_defs += f"    static const {self.data_type} w{i+1}[{self.model_function_prefix}NN_H{i} * {self.model_function_prefix}NN_H{i+1}] = {{"
            for j in range(len(layer_weights)):
                weight_defs += f"{layer_weights[j]}, "
                if j % 16 == 15:
                    weight_defs += "\n        "
            weight_defs = weight_defs[:-2]
            weight_defs += "};\n"

            bias_defs += f"    static const {self.data_type} b{i+1}[{self.model_function_prefix}NN_H{i+1}] = {{"
            for j in range(len(model_json["model_def"]["biases"][i])):
                bias_defs += f"{model_json["model_def"]["biases"][i][j]}, "
            bias_defs = bias_defs[:-2]
            bias_defs += "};\n"

            if i != 0:
                values_defs += f"    {self.data_type} v{i}[{self.model_function_prefix}NN_H{i}];\n"

            i += 1
        defines += f"#define {self.model_function_prefix}NN_H{i} {model_json["model_def"]["layers"][-1][1]}\n"
        
        out += f"{defines}\n"
        out += f"{self.neon_layer_function if self.neon_enabled else self.layer_function}\n"
        out += f"static void {self.model_function_prefix}neural_network(const {self.data_type} *input, {self.data_type} *output) {{\n"
        out += f"{weight_defs}\n{bias_defs}\n{values_defs}\n"

        for k in range(i):
            if k == i-1:
                out += f"    {self.model_function_prefix}layer(v{k}, w{k+1}, b{k+1}, output, {self.model_function_prefix}NN_H{k+1}, {self.model_function_prefix}NN_H{k}, 1);\n"
                out = out[:-4] + "0);\n\n"
            elif k == 0:
                out += f"    {self.model_function_prefix}layer(input, w{k+1}, b{k+1}, v{k+1}, {self.model_function_prefix}NN_H{k+1}, {self.model_function_prefix}NN_H{k}, 1);\n"
            else:
                out += f"    {self.model_function_prefix}layer(v{k}, w{k+1}, b{k+1}, v{k+1}, {self.model_function_prefix}NN_H{k+1}, {self.model_function_prefix}NN_H{k}, 1);\n"

        out += "}\n"
        return out

    def compile_mlp_jinja(self, model_json: dict) -> str:
        with open("templates/binary-model.h.jinja", "r") as f:
            header_template = Template(f.read())
        frac_bits = 0
        if model_json["data_type"] == "int8_t":
            frac_bits = 8 - 1
        elif model_json["data_type"] == "int16_t":
            frac_bits = 16 - 1
        elif model_json["data_type"] == "int32_t":
            frac_bits = 32 - 1
        else:
            raise Exception("Datatype is not allowed! Only use int8_t, int16_t or int32_t")
        return header_template.render(model=model_json, model_function_prefix=self.model_function_prefix, frac_bits=frac_bits)

    def compile_autoencoder_jinja(self, model_json: dict) -> str:
        if model_json["model_def"]["layers"][0][0] != model_json["model_def"]["layers"][-1][1]:
            raise Exception("Model input dimension is not equal to output dimension")
        with open("templates/autoencoder.h.jinja", "r") as f:
            header_template = Template(f.read())
        frac_bits = 0
        if model_json["data_type"] == "int8_t":
            frac_bits = 8 - 1
        elif model_json["data_type"] == "int16_t":
            frac_bits = 16 - 1
        elif model_json["data_type"] == "int32_t":
            frac_bits = 32 - 1
        else:
            raise Exception("Datatype is not allowed! Only use int8_t, int16_t or int32_t")
        return header_template.render(model=model_json, model_function_prefix=self.model_function_prefix, frac_bits=frac_bits)
    
    def compile_random_forest(self, model_json: dict) -> str:
        out = "#include <stdint.h>\n\n"

        estimators = model_json["model_def"]["estimators"]

        def handle_tree(tree, node_number, depth):
            depth_prefix = "    " * depth
            temp_out = ""
            if tree["feature"][node_number] != -2:
                temp_out += f"{depth_prefix}if (input[{tree["feature"][node_number]}] <= {tree["threshold"][node_number]}) {{\n"
                if tree["children_left"][node_number] != -1:
                    temp_out += handle_tree(tree, tree["children_left"][node_number], depth + 1)
                else:
                    temp_out += f"{depth_prefix+"    "}return {tree["value"][node_number][0]};\n"
                    temp_out += f"{depth_prefix}}}\n"
                    return temp_out
                temp_out += f"{depth_prefix}}} else {{\n"
                if tree["children_right"][node_number] != -1:
                    temp_out += handle_tree(tree, tree["children_right"][node_number], depth + 1)
                else:
                    temp_out += f"{depth_prefix+"    "}return {tree["value"][node_number][0]};\n"
                    temp_out += f"{depth_prefix}}}\n"
                    return temp_out

                temp_out += f"{depth_prefix}}}\n"

            else:
                temp_out += f"{depth_prefix}return {tree["value"][node_number][1]};\n"

            return temp_out                
        out += f"#define INPUT_FEATURE_SIZE {model_json["model_def"]["n_features"]}\n\n"

        for i, estimator in enumerate(estimators):
            tree = estimator["tree"]    
            out += f"int random_tree{i}(int32_t *input) {{\n"
            tree_logic = handle_tree(tree, 0, 1)
            out += tree_logic
            out += "}"

        out += f"\n\nint random_forest(int32_t *input) {{\n"
        out += f"    int mal = 0;\n"
        out += f"    int ben = 0;\n"
        for i in range(0, model_json["model_def"]["n_estimators"]):
            out += f"\n    if (random_tree{i}(input)) {{\n"
            out += f"        mal++;\n"
            out += f"    }} else {{\n"
            out += f"        ben++;\n"
            out += f"    }}\n\n"
        out += f"    if (mal > ben) {{\n"
        out += f"        return 1;\n"
        out += f"    }}\n"
        out += f"    else if (ben > mal) {{\n"
        out += f"        return 0;\n"
        out += f"    }}\n"
        out += f"    else {{\n"
        out += f"        return 1;\n"
        out += f"    }}\n"
        out += f"}}"

        return out

def main():
    import argparse

    arg = argparse.ArgumentParser()
    arg.add_argument("--model_path", type=str, required=True, help="Path to the model file")
    arg.add_argument("--output_path", type=str, default="model.h", help="Output for model file")
    arg.add_argument("--model_function_prefix", type=str, default="", help="Prefixes model resources")

    args = arg.parse_args()

    with open(args.model_path, "r") as f:
        model_json = json.load(f)
        model_compiler = ModelCompiler(model_function_prefix=args.model_function_prefix, data_type=model_json["data_type"])

        c_code = ""

        if model_json["type"] == "torch_neural_network":
            #c_code = model_compiler.compile_mlp(model_json)
            c_code = model_compiler.compile_mlp_jinja(model_json=model_json)
        elif model_json["type"] == "scikit_random_forest":
            c_code = model_compiler.compile_random_forest(model_json)
        elif model_json["type"] == "torch_autoencoder":
            c_code = model_compiler.compile_autoencoder_jinja(model_json=model_json)
        with open(args.output_path, "w") as g:
            g.write(c_code)

if __name__ == "__main__":
    main()
