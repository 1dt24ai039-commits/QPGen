import { useState } from "react";
import { Plus, Search, Trash2, Edit2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Badge } from "@/components/ui/badge";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { 
  useListQuestionsApiV1QuestionsGet, 
  useSubjectsApiV1SubjectsGet, 
  useAddQuestionApiV1QuestionsPost, 
  useRemoveQuestionApiV1QuestionsQuestionIdDelete,
  getListQuestionsApiV1QuestionsGetQueryKey
} from "@workspace/api-client-react";
import { useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

export default function Questions() {
  const queryClient = useQueryClient();
  const [isAddModalOpen, setIsAddModalOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [selectedBloom, setSelectedBloom] = useState("All");
  const [selectedDifficulty, setSelectedDifficulty] = useState("All");
  
  const [newQuestion, setNewQuestion] = useState({
    text: "",
    subject_id: "",
    course_outcome: "CO1",
    bloom_level: "L1",
    difficulty: "Easy",
    marks: 5,
    module_number: 1
  });

  const { data: subjects = [] } = useSubjectsApiV1SubjectsGet();

  const { data: questions = [], isLoading: isLoadingQuestions } = useListQuestionsApiV1QuestionsGet({
    search: search || undefined,
    bloom_level: selectedBloom !== "All" ? selectedBloom : undefined,
    difficulty: selectedDifficulty !== "All" ? selectedDifficulty : undefined,
  });

  const addQuestionMutation = useAddQuestionApiV1QuestionsPost({
    mutation: {
      onSuccess: () => {
        queryClient.invalidateQueries({ queryKey: [getListQuestionsApiV1QuestionsGetQueryKey()] });
        setIsAddModalOpen(false);
        setNewQuestion({
          text: "",
          subject_id: "",
          course_outcome: "CO1",
          bloom_level: "L1",
          difficulty: "Easy",
          marks: 5,
          module_number: 1
        });
        toast.success("Question added successfully");
      },
      onError: (err: any) => toast.error(`Failed to add question: ${err.message}`)
    }
  });

  const deleteQuestionMutation = useRemoveQuestionApiV1QuestionsQuestionIdDelete({
    mutation: {
      onSuccess: () => {
        queryClient.invalidateQueries({ queryKey: [getListQuestionsApiV1QuestionsGetQueryKey()] });
        toast.success("Question deleted successfully");
      },
      onError: () => {
        toast.error("Failed to delete question");
      }
    }
  });

  const handleAddQuestion = () => {
    if (!newQuestion.text || !newQuestion.subject_id) {
      toast.error("Please enter question text and select a subject");
      return;
    }
    addQuestionMutation.mutate({
      data: {
        ...newQuestion,
        subject_id: parseInt(newQuestion.subject_id)
      }
    });
  };

  const getDifficultyColor = (diff: string) => {
    switch (diff.toLowerCase()) {
      case 'easy': return 'bg-green-100 text-green-800 dark:bg-green-900 dark:text-green-300';
      case 'medium': return 'bg-amber-100 text-amber-800 dark:bg-amber-900 dark:text-amber-300';
      case 'hard': return 'bg-red-100 text-red-800 dark:bg-red-900 dark:text-red-300';
      default: return 'bg-gray-100 text-gray-800';
    }
  };

  const getBloomColor = (level: string) => {
    return 'bg-blue-100 text-blue-800 border-blue-200 dark:bg-blue-900 dark:text-blue-300 dark:border-blue-800';
  };

  const handleDelete = (id: number) => {
    if (confirm("Are you sure you want to delete this question?")) {
      deleteQuestionMutation.mutate({ questionId: id });
    }
  };

  const getSubjectName = (subjectId: number) => {
    return subjects.find(s => s.id === subjectId)?.name || `Subject ${subjectId}`;
  };

  return (
    <div className="space-y-8 pb-10">
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div>
          <h1 className="text-3xl font-bold tracking-tight font-serif">Question Bank</h1>
          <p className="text-muted-foreground mt-1">Manage and curate questions for your standardized papers.</p>
        </div>
        <Dialog open={isAddModalOpen} onOpenChange={setIsAddModalOpen}>
          <DialogTrigger asChild>
            <Button className="hover-elevate">
              <Plus className="mr-2 h-4 w-4" /> Add Question
            </Button>
          </DialogTrigger>
          <DialogContent className="sm:max-w-[600px]">
            <DialogHeader>
              <DialogTitle className="text-2xl font-serif">Add New Question</DialogTitle>
              <DialogDescription>Add a new question to the central repository.</DialogDescription>
            </DialogHeader>
            <div className="grid gap-4 py-4">
              <div className="space-y-2">
                <Label htmlFor="question">Question Text</Label>
                <Textarea 
                  id="question" 
                  placeholder="Enter the full question text..." 
                  className="min-h-[100px]" 
                  value={newQuestion.text}
                  onChange={(e) => setNewQuestion(prev => ({ ...prev, text: e.target.value }))}
                />
              </div>
              <div className="grid grid-cols-2 gap-4">
                <div className="space-y-2">
                  <Label>Subject</Label>
                  <Select 
                    value={newQuestion.subject_id} 
                    onValueChange={(val) => setNewQuestion(prev => ({ ...prev, subject_id: val }))}
                  >
                    <SelectTrigger><SelectValue placeholder="Select subject" /></SelectTrigger>
                    <SelectContent>
                      {subjects.map(s => (
                        <SelectItem key={s.id} value={`${s.id}`}>{s.name}</SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-2">
                  <Label>Module Number</Label>
                  <Select 
                    value={newQuestion.module_number.toString()} 
                    onValueChange={(val) => setNewQuestion(prev => ({ ...prev, module_number: parseInt(val) }))}
                  >
                    <SelectTrigger><SelectValue placeholder="Select module" /></SelectTrigger>
                    <SelectContent>
                      {[1,2,3,4,5,6,7,8,9,10].map(m => <SelectItem key={m} value={`${m}`}>Module {m}</SelectItem>)}
                    </SelectContent>
                  </Select>
                </div>
              </div>
              <div className="grid grid-cols-4 gap-4">
                <div className="space-y-2">
                  <Label>CO Tag</Label>
                  <Select 
                    value={newQuestion.course_outcome} 
                    onValueChange={(val) => setNewQuestion(prev => ({ ...prev, course_outcome: val }))}
                  >
                    <SelectTrigger><SelectValue placeholder="CO" /></SelectTrigger>
                    <SelectContent>
                      {["CO1","CO2","CO3","CO4","CO5"].map(co => <SelectItem key={co} value={co}>{co}</SelectItem>)}
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-2">
                  <Label>Bloom's</Label>
                  <Select 
                    value={newQuestion.bloom_level} 
                    onValueChange={(val) => setNewQuestion(prev => ({ ...prev, bloom_level: val }))}
                  >
                    <SelectTrigger><SelectValue placeholder="L" /></SelectTrigger>
                    <SelectContent>
                      {["L1","L2","L3","L4","L5","L6"].map(l => <SelectItem key={l} value={l}>{l}</SelectItem>)}
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-2">
                  <Label>Difficulty</Label>
                  <Select 
                    value={newQuestion.difficulty} 
                    onValueChange={(val) => setNewQuestion(prev => ({ ...prev, difficulty: val }))}
                  >
                    <SelectTrigger><SelectValue placeholder="Diff" /></SelectTrigger>
                    <SelectContent>
                      <SelectItem value="Easy">Easy</SelectItem>
                      <SelectItem value="Medium">Medium</SelectItem>
                      <SelectItem value="Hard">Hard</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-2">
                  <Label>Marks</Label>
                  <Input 
                    type="number" 
                    value={newQuestion.marks} 
                    onChange={(e) => setNewQuestion(prev => ({ ...prev, marks: parseInt(e.target.value) || 0 }))}
                  />
                </div>
              </div>
            </div>
            <DialogFooter>
              <Button variant="outline" onClick={() => setIsAddModalOpen(false)}>Cancel</Button>
              <Button 
                onClick={handleAddQuestion} 
                disabled={addQuestionMutation.isPending}
              >
                {addQuestionMutation.isPending ? "Saving..." : "Save Question"}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      </div>

      <div className="flex flex-col sm:flex-row gap-4 items-center bg-card p-4 rounded-lg border shadow-sm">
        <div className="relative flex-1 w-full">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" />
          <Input 
            placeholder="Search questions, subjects, or tags..." 
            className="pl-9 w-full bg-background"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>
        <div className="flex gap-2 w-full sm:w-auto">
          <Select value={selectedBloom} onValueChange={setSelectedBloom}>
            <SelectTrigger className="w-[130px] bg-background">
              <SelectValue placeholder="Bloom Level" />
            </SelectTrigger>
            <SelectContent>
              {["All", "L1", "L2", "L3", "L4", "L5", "L6"].map(l => <SelectItem key={l} value={l}>{l}</SelectItem>)}
            </SelectContent>
          </Select>
          <Select value={selectedDifficulty} onValueChange={setSelectedDifficulty}>
            <SelectTrigger className="w-[130px] bg-background">
              <SelectValue placeholder="Difficulty" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="All">All</SelectItem>
              <SelectItem value="Easy">Easy</SelectItem>
              <SelectItem value="Medium">Medium</SelectItem>
              <SelectItem value="Hard">Hard</SelectItem>
            </SelectContent>
          </Select>
        </div>
      </div>

      <div className="bg-card border rounded-lg shadow-sm overflow-hidden">
        <Table>
          <TableHeader className="bg-muted/50">
            <TableRow>
              <TableHead className="w-16">No.</TableHead>
              <TableHead className="w-1/2">Question Text</TableHead>
              <TableHead>Subject</TableHead>
              <TableHead className="text-center">Tags</TableHead>
              <TableHead className="text-center">Marks</TableHead>
              <TableHead className="text-right">Actions</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {isLoadingQuestions ? (
              <TableRow>
                <TableCell colSpan={6} className="h-32 text-center text-muted-foreground">
                  Loading questions...
                </TableCell>
              </TableRow>
            ) : questions.length > 0 ? (
              questions.map((q, idx) => (
                <TableRow key={q.id} className="hover:bg-muted/20">
                  <TableCell className="font-medium text-muted-foreground">{idx + 1}</TableCell>
                  <TableCell>
                    <p className="line-clamp-2 text-sm leading-relaxed">{q.text}</p>
                  </TableCell>
                  <TableCell className="text-sm text-muted-foreground">{getSubjectName(q.subject_id)}</TableCell>
                  <TableCell>
                    <div className="flex flex-wrap gap-1 justify-center">
                      <Badge variant="outline" className="text-xs">{q.course_outcome}</Badge>
                      <Badge variant="outline" className={`text-xs ${getBloomColor(q.bloom_level)}`}>{q.bloom_level}</Badge>
                      <Badge variant="secondary" className={`text-xs ${getDifficultyColor(q.difficulty)}`}>{q.difficulty}</Badge>
                    </div>
                  </TableCell>
                  <TableCell className="text-center font-medium">{q.marks}</TableCell>
                  <TableCell className="text-right">
                    <div className="flex justify-end gap-1">
                      <Button variant="ghost" size="icon" className="h-8 w-8 text-muted-foreground hover:text-primary">
                        <Edit2 className="h-4 w-4" />
                      </Button>
                      <Button 
                        variant="ghost" 
                        size="icon" 
                        className="h-8 w-8 text-muted-foreground hover:text-destructive"
                        onClick={() => handleDelete(q.id)}
                      >
                        <Trash2 className="h-4 w-4" />
                      </Button>
                    </div>
                  </TableCell>
                </TableRow>
              ))
            ) : (
              <TableRow>
                <TableCell colSpan={6} className="h-32 text-center text-muted-foreground">
                  No questions found.
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </div>
    </div>
  );
}
